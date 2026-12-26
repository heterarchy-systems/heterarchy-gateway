"""Screenless background reconciler and failed-write retry coordinator for Discussion notifications."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.console.utils.notification_key_utils import build_recipient_namespace
from app.console.utils.notification_reconcile_utils import (
    reconcile_missed_discussion_completions,
    reconcile_session_completion,
)
from app.console.utils.redis_resp_client import parse_redis_endpoint
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_LOGGER = logging.getLogger(__name__)
_DEFAULT_SCOPE_KEY = "__default__"


@dataclass(frozen=True, slots=True, kw_only=True)
class _TrackedRecipientTarget:
    """Bounded in-memory recipient scope tracked for screenless background reconciliation."""

    scope_key: str
    recipient_id: str | None
    authorization: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _PendingSessionRetry:
    """Failed notification persist target queued for screenless background retry."""

    scope_key: str
    recipient_id: str | None
    authorization: str | None
    session_id: str
    is_missed_recovery: bool


def _scope_key_for_recipient(*, recipient_id: str | None) -> str:
    """Map an optional opaque recipient ID to a bounded dictionary key.

    Args:
        recipient_id: Opaque recipient identifier or None for default unscoped local mode.
    Return:
        Stable non-empty dictionary key.
    """
    result = recipient_id if recipient_id is not None else _DEFAULT_SCOPE_KEY
    return result


def _command_timeout_seconds() -> float:
    """Return bounded Redis socket timeout in seconds.

    Args:
        None.
    Return:
        Timeout duration in seconds.
    """
    result = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0
    return result


def _upsert_bounded_recipient(
    *,
    targets: dict[str, _TrackedRecipientTarget],
    recipient_id: str | None,
    authorization: str | None,
) -> str:
    """Insert or refresh a tracked recipient target while enforcing MAX_TRACKED_RECIPIENTS.

    Args:
        targets: Mutable recipient registry mapping scope keys to targets.
        recipient_id: Opaque recipient identifier or None for default local mode.
        authorization: Optional bearer credential forwarded to Orchestration.
    Return:
        Registered scope key.
    """
    scope_key = _scope_key_for_recipient(recipient_id=recipient_id)
    if scope_key in targets:
        del targets[scope_key]
    elif len(targets) >= int(ConsoleNotificationBudgetEnum.MAX_TRACKED_RECIPIENTS):
        oldest_key = next(iter(targets))
        del targets[oldest_key]
    targets[scope_key] = _TrackedRecipientTarget(
        scope_key=scope_key,
        recipient_id=recipient_id,
        authorization=authorization,
    )
    return scope_key


def _upsert_bounded_retry(
    *,
    retries: dict[tuple[str, str], _PendingSessionRetry],
    recipient_id: str | None,
    authorization: str | None,
    session_id: str,
    is_missed_recovery: bool,
) -> None:
    """Queue a session retry target while enforcing MAX_PENDING_RETRY_TARGETS.

    Args:
        retries: Mutable pending retry mapping keyed by ``(scope_key, session_id)``.
        recipient_id: Opaque recipient identifier or None for default local mode.
        authorization: Optional bearer credential forwarded to Orchestration.
        session_id: Target Discussion session identifier.
        is_missed_recovery: True when queued from offline recovery; False from live ``done``.
    Return:
        None.
    """
    scope_key = _scope_key_for_recipient(recipient_id=recipient_id)
    retry_key = (scope_key, session_id)
    if retry_key in retries:
        del retries[retry_key]
    elif len(retries) >= int(ConsoleNotificationBudgetEnum.MAX_PENDING_RETRY_TARGETS):
        oldest_key = next(iter(retries))
        del retries[oldest_key]
    retries[retry_key] = _PendingSessionRetry(
        scope_key=scope_key,
        recipient_id=recipient_id,
        authorization=authorization,
        session_id=session_id,
        is_missed_recovery=is_missed_recovery,
    )


async def _drain_pending_session_retries(
    *,
    redis_url: str,
    orchestration_base_url: str,
    client: httpx.AsyncClient,
    redis_pool: RedisConnectionPool,
    retries: dict[tuple[str, str], _PendingSessionRetry],
    now_ms: int,
) -> int:
    """Retry failed session-completion notification writes without requiring an active viewer.

    Args:
        redis_url: Configured Redis endpoint URL.
        orchestration_base_url: Validated Orchestration base URL.
        client: Shared bounded async HTTP client.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        retries: Mutable pending retry queue updated in place as entries succeed.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Count of pending retries that resolved cleanly.
    """
    if not retries:
        return 0
    endpoint = parse_redis_endpoint(redis_url=redis_url)
    timeout_seconds = _command_timeout_seconds()
    resolved = 0
    snapshot = list(retries.items())
    for retry_key, pending in snapshot:
        calling = OrchestrationCalling(
            client=client,
            base_url=orchestration_base_url,
            authorization=pending.authorization,
        )
        namespace = build_recipient_namespace(recipient_id=pending.recipient_id)
        try:
            await reconcile_session_completion(
                endpoint=endpoint,
                orchestration_calling=calling,
                session_id=pending.session_id,
                now_ms=now_ms,
                timeout_seconds=timeout_seconds,
                redis_pool=redis_pool,
                namespace=namespace,
                is_missed_recovery=pending.is_missed_recovery,
                publish_pubsub=True,
                raise_on_redis_error=True,
            )
            retries.pop(retry_key, None)
            resolved += 1
        except BaseExcept:
            _LOGGER.debug(
                "Deferred screenless notification retry for session %s; Redis still unavailable",
                pending.session_id,
            )
    return resolved


async def _poll_tracked_recipients(
    *,
    redis_url: str,
    orchestration_base_url: str,
    client: httpx.AsyncClient,
    redis_pool: RedisConnectionPool,
    targets: list[_TrackedRecipientTarget],
    now_ms: int,
) -> int:
    """Reconcile missed Discussion completions across all tracked recipients screenlessly.

    Args:
        redis_url: Configured Redis endpoint URL.
        orchestration_base_url: Validated Orchestration base URL.
        client: Shared bounded async HTTP client.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        targets: Ordered snapshot of tracked recipient targets.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Number of recipient scopes for which one or more completions were persisted.
    """
    endpoint = parse_redis_endpoint(redis_url=redis_url)
    timeout_seconds = _command_timeout_seconds()
    synced_scopes = 0
    for target in targets:
        calling = OrchestrationCalling(
            client=client,
            base_url=orchestration_base_url,
            authorization=target.authorization,
        )
        namespace = build_recipient_namespace(recipient_id=target.recipient_id)
        try:
            wrote = await reconcile_missed_discussion_completions(
                endpoint=endpoint,
                orchestration_calling=calling,
                now_ms=now_ms,
                timeout_seconds=timeout_seconds,
                redis_pool=redis_pool,
                namespace=namespace,
                publish_pubsub=True,
                fetch_multi_epoch_details=True,
            )
            if wrote:
                synced_scopes += 1
        except BaseExcept:
            _LOGGER.debug(
                "Skipping screenless poll for scope %s; Redis unavailable", target.scope_key
            )
    return synced_scopes


def _resolve_reconcile_targets(
    *,
    registered_targets: dict[str, _TrackedRecipientTarget],
    fallback_loader: Callable[[], str | None],
) -> list[_TrackedRecipientTarget]:
    """Snapshot tracked recipients or materialize the default local fallback scope.

    Args:
        registered_targets: Registered recipient targets keyed by scope key.
        fallback_loader: Callback reading the local desktop operator token (or None).
    Return:
        Ordered list of recipient targets for one screenless reconciliation pass.
    """
    targets = list(registered_targets.values())
    if not targets:
        fallback_auth = fallback_loader()
        if fallback_auth is not None:
            targets.append(
                _TrackedRecipientTarget(
                    scope_key=_DEFAULT_SCOPE_KEY,
                    recipient_id=None,
                    authorization=fallback_auth,
                )
            )
    return targets


class ConsoleNotificationReconciler:
    """Application-scoped screenless reconciler for missed completions and failed Redis writes."""

    def __init__(
        self,
        *,
        redis_url: str,
        orchestration_base_url: str,
        client: httpx.AsyncClient,
        redis_pool: RedisConnectionPool,
        fallback_authorization_loader: Callable[[], str | None],
        poll_interval_seconds: float = float(
            ConsoleNotificationBudgetEnum.RECONCILE_POLL_INTERVAL_SECONDS
        ),
    ) -> None:
        """Initialize the bounded screenless reconciliation coordinator.

        Args:
            redis_url: Validated Redis TCP URL.
            orchestration_base_url: Validated Orchestration HTTP base URL.
            client: Lifespan-managed async HTTP client used for Orchestration reads.
            redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
            fallback_authorization_loader: Callback reading local desktop operator token.
            poll_interval_seconds: Interval between periodic screenless reconciliation passes.
        Return:
            None.
        """
        self._redis_url = redis_url
        self._orchestration_base_url = orchestration_base_url
        self._client = client
        self._redis_pool = redis_pool
        self._fallback_authorization_loader = fallback_authorization_loader
        self._poll_interval_seconds = max(0.05, poll_interval_seconds)
        self._targets: dict[str, _TrackedRecipientTarget] = {}
        self._pending_retries: dict[tuple[str, str], _PendingSessionRetry] = {}
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def register_recipient(
        self,
        *,
        recipient_id: str | None,
        authorization: str | None,
    ) -> None:
        """Track a recipient scope for periodic screenless completion reconciliation.

        Args:
            recipient_id: Explicit opaque recipient ID or None for default local mode.
            authorization: Authorization header value forwarded to Orchestration for this scope.
        Return:
            None.
        """
        resolved_auth = (
            authorization
            if authorization is not None
            else (self._fallback_authorization_loader() if recipient_id is None else None)
        )
        _upsert_bounded_recipient(
            targets=self._targets,
            recipient_id=recipient_id,
            authorization=resolved_auth,
        )

    def enqueue_session_retry(
        self,
        *,
        session_id: str,
        recipient_id: str | None,
        authorization: str | None,
        is_missed_recovery: bool = False,
    ) -> None:
        """Record a failed completion notification persist for screenless background retry.

        Args:
            session_id: Target Discussion session identifier.
            recipient_id: Explicit opaque recipient ID or None for default local mode.
            authorization: Authorization header forwarded to Orchestration on retry.
            is_missed_recovery: True when queued from offline recovery; False for live ``done``.
        Return:
            None.
        """
        _upsert_bounded_recipient(
            targets=self._targets,
            recipient_id=recipient_id,
            authorization=authorization,
        )
        _upsert_bounded_retry(
            retries=self._pending_retries,
            recipient_id=recipient_id,
            authorization=authorization,
            session_id=session_id,
            is_missed_recovery=is_missed_recovery,
        )

    def pending_retry_count(self) -> int:
        """Return the number of session completions currently queued for background retry.

        Args:
            None.
        Return:
            Non-negative pending retry count.
        """
        count = len(self._pending_retries)
        return count

    async def reconcile_session_now(
        self,
        *,
        session_id: str,
        orchestration_calling: OrchestrationCalling,
        recipient_id: str | None,
        authorization: str | None,
        is_missed_recovery: bool = False,
    ) -> bool:
        """Verify authoritative Orchestration completion and persist; queue retry if Redis fails.

        Args:
            session_id: Discussion session identifier triggered by ``done`` or decline.
            orchestration_calling: Caller-scoped authorized Orchestration client.
            recipient_id: Opaque recipient scope identifier or None for default local scope.
            authorization: Caller authorization value retained in memory for bounded retry.
            is_missed_recovery: True when invoked from offline recovery; False for live trigger.
        Return:
            True when a completion notification was persisted; False when skipped or deferred.
        """
        self.register_recipient(recipient_id=recipient_id, authorization=authorization)
        endpoint = parse_redis_endpoint(redis_url=self._redis_url)
        namespace = build_recipient_namespace(recipient_id=recipient_id)
        try:
            wrote = await reconcile_session_completion(
                endpoint=endpoint,
                orchestration_calling=orchestration_calling,
                session_id=session_id,
                now_ms=now_epoch_ms(),
                timeout_seconds=_command_timeout_seconds(),
                redis_pool=self._redis_pool,
                namespace=namespace,
                is_missed_recovery=is_missed_recovery,
                publish_pubsub=True,
                raise_on_redis_error=True,
            )
            self._pending_retries.pop(
                (_scope_key_for_recipient(recipient_id=recipient_id), session_id),
                None,
            )
            result = wrote
            return result
        except BaseExcept:
            self.enqueue_session_retry(
                session_id=session_id,
                recipient_id=recipient_id,
                authorization=authorization,
                is_missed_recovery=is_missed_recovery,
            )
            deferred = False
            return deferred

    async def run_once(
        self,
        *,
        now_ms: int | None = None,
    ) -> int:
        """Execute one deterministic screenless pass draining retries and polling tracked scopes.

        Args:
            now_ms: Optional explicit epoch millisecond clock for deterministic tests.
        Return:
            Total count of resolved retries plus scopes with newly persisted completions.
        """
        effective_now = now_ms if now_ms is not None else now_epoch_ms()
        targets = _resolve_reconcile_targets(
            registered_targets=self._targets,
            fallback_loader=self._fallback_authorization_loader,
        )
        resolved_retries = await _drain_pending_session_retries(
            redis_url=self._redis_url,
            orchestration_base_url=self._orchestration_base_url,
            client=self._client,
            redis_pool=self._redis_pool,
            retries=self._pending_retries,
            now_ms=effective_now,
        )
        synced_scopes = await _poll_tracked_recipients(
            redis_url=self._redis_url,
            orchestration_base_url=self._orchestration_base_url,
            client=self._client,
            redis_pool=self._redis_pool,
            targets=targets,
            now_ms=effective_now,
        )
        total = resolved_retries + synced_scopes
        return total

    def start(self) -> None:
        """Start the periodic screenless reconciliation background task once.

        Args:
            None.
        Return:
            None.
        """
        if self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._poll_loop())

    async def _poll_loop(self) -> None:
        """Periodically drain failed writes and reconcile missed completions until stopped.

        Args:
            None.
        Return:
            None.
        """
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._poll_interval_seconds,
                )
                break
            except TimeoutError:
                pass
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOGGER.debug("Screenless notification reconciliation iteration failed")

    async def aclose(self) -> None:
        """Stop and await the background reconciliation task cleanly on shutdown.

        Args:
            None.
        Return:
            None.
        """
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
