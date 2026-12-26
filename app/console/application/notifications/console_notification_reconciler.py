"""Screenless background reconciler and failed-write retry coordinator for Discussion notifications."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.console.utils.notification_key_utils import (
    build_recipient_namespace,
    local_notification_recipient_id,
)
from app.console.utils.notification_reconcile_utils import (
    reconcile_missed_discussion_completions,
    reconcile_session_completion,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class _TrackedRecipientTarget:
    """Bounded in-memory recipient scope tracked for screenless background reconciliation."""

    recipient_id: str
    authorization: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _PendingSessionRetry:
    """Failed notification persist target queued for screenless background retry."""

    recipient_id: str
    authorization: str | None
    session_id: str
    is_missed_recovery: bool
    queued_at_ms: int


def _command_timeout_seconds() -> float:
    """Return bounded Redis socket timeout in seconds.

    Return:
        Timeout duration in seconds.
    """
    result = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0
    return result


def _upsert_bounded_recipient(
    *,
    targets: dict[str, _TrackedRecipientTarget],
    recipient_id: str,
    authorization: str | None,
) -> None:
    """Insert or refresh a tracked recipient target while enforcing MAX_TRACKED_RECIPIENTS.

    A refresh without a credential keeps the stored one.

    Args:
        targets: Mutable recipient registry keyed by recipient ID.
        recipient_id: Opaque recipient identifier.
        authorization: Optional bearer credential forwarded to Orchestration.
    """
    if recipient_id in targets:
        stored = targets.pop(recipient_id)
        authorization = authorization if authorization is not None else stored.authorization
    elif len(targets) >= int(ConsoleNotificationBudgetEnum.MAX_TRACKED_RECIPIENTS):
        oldest_key = next(iter(targets))
        del targets[oldest_key]
    targets[recipient_id] = _TrackedRecipientTarget(
        recipient_id=recipient_id,
        authorization=authorization,
    )


def _upsert_bounded_retry(
    *,
    retries: dict[tuple[str, str], _PendingSessionRetry],
    recipient_id: str,
    authorization: str | None,
    session_id: str,
    is_missed_recovery: bool,
    queued_at_ms: int,
) -> None:
    """Queue a session retry target while enforcing MAX_PENDING_RETRY_TARGETS.

    Queueing the same session again without a credential keeps the stored one.

    Args:
        retries: Mutable pending retry mapping keyed by ``(recipient_id, session_id)``.
        recipient_id: Opaque recipient identifier.
        authorization: Optional bearer credential forwarded to Orchestration.
        session_id: Target Discussion session identifier.
        is_missed_recovery: True when queued from offline recovery; False from live ``done``.
        queued_at_ms: Unix epoch milliseconds from which the retry ages out.
    """
    retry_key = (recipient_id, session_id)
    if retry_key in retries:
        stored = retries.pop(retry_key)
        authorization = authorization if authorization is not None else stored.authorization
    elif len(retries) >= int(ConsoleNotificationBudgetEnum.MAX_PENDING_RETRY_TARGETS):
        oldest_key = next(iter(retries))
        del retries[oldest_key]
    retries[retry_key] = _PendingSessionRetry(
        recipient_id=recipient_id,
        authorization=authorization,
        session_id=session_id,
        is_missed_recovery=is_missed_recovery,
        queued_at_ms=queued_at_ms,
    )


async def _drain_pending_session_retries(
    *,
    orchestration_base_url: str,
    client: httpx.AsyncClient,
    redis_pool: RedisConnectionPool,
    retries: dict[tuple[str, str], _PendingSessionRetry],
    targets: dict[str, _TrackedRecipientTarget],
    now_ms: int,
) -> int:
    """Retry failed session-completion notification writes without requiring an active viewer.

    Entries older than the notification retention are dropped: their notification would be
    outside the retained window as well.

    Args:
        orchestration_base_url: Validated Orchestration base URL.
        client: Shared bounded async HTTP client.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        retries: Mutable pending retry queue updated in place as entries succeed or expire.
        targets: Tracked recipients holding the newest credential of each recipient.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Count of pending retries that resolved cleanly.
    """
    if not retries:
        return 0
    timeout_seconds = _command_timeout_seconds()
    resolved = 0
    expired_before_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    snapshot = list(retries.items())
    for retry_key, pending in snapshot:
        if pending.queued_at_ms < expired_before_ms and retries.get(retry_key) is pending:
            _LOGGER.warning("Dropping expired notification retry for %s", pending.session_id)
            del retries[retry_key]
            continue
        target = targets.get(pending.recipient_id)
        newest_authorization = target.authorization if target is not None else None
        calling = OrchestrationCalling(
            client=client,
            base_url=orchestration_base_url,
            authorization=(
                newest_authorization if newest_authorization is not None else pending.authorization
            ),
            trace=None,
            session_id=None,
        )
        namespace = build_recipient_namespace(recipient_id=pending.recipient_id)
        try:
            await reconcile_session_completion(
                orchestration_calling=calling,
                session_id=pending.session_id,
                now_ms=now_ms,
                timeout_seconds=timeout_seconds,
                redis_pool=redis_pool,
                namespace=namespace,
                is_missed_recovery=pending.is_missed_recovery,
            )
            # A newer trigger may have replaced the entry while this one was in flight.
            if retries.get(retry_key) is pending:
                del retries[retry_key]
            resolved += 1
        except BaseExcept:
            _LOGGER.debug(
                "Deferred screenless notification retry for session %s",
                pending.session_id,
            )
    return resolved


async def _poll_tracked_recipients(
    *,
    orchestration_base_url: str,
    client: httpx.AsyncClient,
    redis_pool: RedisConnectionPool,
    targets: list[_TrackedRecipientTarget],
    now_ms: int,
) -> int:
    """Reconcile missed Discussion completions across all tracked recipients screenlessly.

    Args:
        orchestration_base_url: Validated Orchestration base URL.
        client: Shared bounded async HTTP client.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        targets: Ordered snapshot of tracked recipient targets.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Number of recipient scopes for which one or more completions were persisted.
    """
    timeout_seconds = _command_timeout_seconds()
    synced_scopes = 0
    for target in targets:
        calling = OrchestrationCalling(
            client=client,
            base_url=orchestration_base_url,
            authorization=target.authorization,
            trace=None,
            session_id=None,
        )
        namespace = build_recipient_namespace(recipient_id=target.recipient_id)
        try:
            wrote = await reconcile_missed_discussion_completions(
                orchestration_calling=calling,
                now_ms=now_ms,
                timeout_seconds=timeout_seconds,
                redis_pool=redis_pool,
                namespace=namespace,
                publish_pubsub=True,
            )
            if wrote:
                synced_scopes += 1
        except BaseExcept:
            _LOGGER.debug(
                "Skipping screenless poll for scope %s; Redis unavailable", target.recipient_id
            )
    return synced_scopes


def _resolve_reconcile_targets(
    *,
    registered_targets: dict[str, _TrackedRecipientTarget],
    fallback_loader: Callable[[], str | None],
) -> list[_TrackedRecipientTarget]:
    """Snapshot tracked recipients or materialize the default local fallback scope.

    Args:
        registered_targets: Registered recipient targets keyed by recipient ID.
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
                    recipient_id=local_notification_recipient_id(),
                    authorization=fallback_auth,
                )
            )
    return targets


class ConsoleNotificationReconciler:
    """Application-scoped screenless reconciler for missed completions and failed Redis writes."""

    def __init__(
        self,
        *,
        orchestration_base_url: str,
        client: httpx.AsyncClient,
        redis_pool: RedisConnectionPool,
        fallback_authorization_loader: Callable[[], str | None],
    ) -> None:
        """Initialize the bounded screenless reconciliation coordinator.

        Args:
            orchestration_base_url: Validated Orchestration HTTP base URL.
            client: Lifespan-managed async HTTP client used for Orchestration reads.
            redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
            fallback_authorization_loader: Callback reading local desktop operator token.
        Return:
            None.
        """
        self._orchestration_base_url = orchestration_base_url
        self._client = client
        self._redis_pool = redis_pool
        self._fallback_authorization_loader = fallback_authorization_loader
        self._targets: dict[str, _TrackedRecipientTarget] = {}
        self._pending_retries: dict[tuple[str, str], _PendingSessionRetry] = {}
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def _resolve_authorization(self, *, authorization: str | None) -> str | None:
        """Prefer the caller credential, else use the local desktop operator token.

        Args:
            authorization: Explicit caller credential, or None for a local caller.
        Return:
            Credential used for background Orchestration reads, or None when neither exists.
        """
        result = (
            authorization if authorization is not None else self._fallback_authorization_loader()
        )
        return result

    def register_recipient(
        self,
        *,
        recipient_id: str,
        authorization: str | None,
    ) -> None:
        """Track a recipient scope for periodic screenless completion reconciliation.

        Args:
            recipient_id: Explicit opaque recipient ID.
            authorization: Explicit caller credential, or None to use the local operator token.
        Return:
            None.
        """
        _upsert_bounded_recipient(
            targets=self._targets,
            recipient_id=recipient_id,
            authorization=self._resolve_authorization(authorization=authorization),
        )

    def enqueue_session_retry(
        self,
        *,
        session_id: str,
        recipient_id: str,
        authorization: str | None,
        is_missed_recovery: bool,
    ) -> None:
        """Record a failed completion notification persist for screenless background retry.

        Args:
            session_id: Target Discussion session identifier.
            recipient_id: Explicit opaque recipient ID.
            authorization: Explicit caller credential, or None to use the local operator token.
            is_missed_recovery: True when queued from offline recovery; False for live ``done``.
        Return:
            None.
        """
        resolved_auth = self._resolve_authorization(authorization=authorization)
        _upsert_bounded_recipient(
            targets=self._targets,
            recipient_id=recipient_id,
            authorization=resolved_auth,
        )
        _upsert_bounded_retry(
            retries=self._pending_retries,
            recipient_id=recipient_id,
            authorization=resolved_auth,
            session_id=session_id,
            is_missed_recovery=is_missed_recovery,
            queued_at_ms=now_epoch_ms(),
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
        recipient_id: str,
        authorization: str | None,
        is_missed_recovery: bool,
    ) -> bool:
        """Verify authoritative Orchestration completion and persist; queue a retry on failure.

        Args:
            session_id: Discussion session identifier triggered by ``done`` or decline.
            orchestration_calling: Caller-scoped authorized Orchestration client.
            recipient_id: Opaque recipient scope identifier.
            authorization: Caller authorization value retained in memory for bounded retry.
            is_missed_recovery: True when invoked from offline recovery; False for live trigger.
        Return:
            True when a completion notification was persisted; False when skipped or deferred.
        """
        self.register_recipient(recipient_id=recipient_id, authorization=authorization)
        namespace = build_recipient_namespace(recipient_id=recipient_id)
        try:
            wrote = await reconcile_session_completion(
                orchestration_calling=orchestration_calling,
                session_id=session_id,
                now_ms=now_epoch_ms(),
                timeout_seconds=_command_timeout_seconds(),
                redis_pool=self._redis_pool,
                namespace=namespace,
                is_missed_recovery=is_missed_recovery,
            )
            self._pending_retries.pop(
                (recipient_id, session_id),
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

    async def run_once(self) -> int:
        """Execute one deterministic screenless pass draining retries and polling tracked scopes.

        Args:
            None.
        Return:
            Total count of resolved retries plus scopes with newly persisted completions.
        """
        now_ms = now_epoch_ms()
        targets = _resolve_reconcile_targets(
            registered_targets=self._targets,
            fallback_loader=self._fallback_authorization_loader,
        )
        resolved_retries = await _drain_pending_session_retries(
            orchestration_base_url=self._orchestration_base_url,
            client=self._client,
            redis_pool=self._redis_pool,
            retries=self._pending_retries,
            targets=self._targets,
            now_ms=now_ms,
        )
        synced_scopes = await _poll_tracked_recipients(
            orchestration_base_url=self._orchestration_base_url,
            client=self._client,
            redis_pool=self._redis_pool,
            targets=targets,
            now_ms=now_ms,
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
                    timeout=float(ConsoleNotificationBudgetEnum.RECONCILE_POLL_INTERVAL_SECONDS),
                )
                break
            except TimeoutError:
                pass
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOGGER.warning(
                    "Screenless notification reconciliation iteration failed", exc_info=True
                )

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
