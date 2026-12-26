"""U2 category filtering and atomic batch triage application for Console notifications."""

from __future__ import annotations

from functools import partial

from app.console.application.notifications.console_notification_app import (
    count_unread_after_mutation,
    load_active_notification_items,
    load_reconciled_notification_snapshot,
    notification_command_timeout_seconds,
)
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
)
from app.console.schema.notifications.console_notification_triage_schema import (
    ConsoleNotificationListFilter,
    ConsoleNotificationTriageRequest,
    ConsoleNotificationTriageResponse,
)
from app.console.utils.notification_cas_utils import (
    open_notification_cas_session,
    publish_notification_event,
    read_notification_revision,
    update_item_on_session,
)
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
    copy_notification_with_state,
    notification_store_unavailable_error,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTriageActionEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import RedisRespError


def filter_notification_items(
    *,
    items: list[ConsoleNotificationItem],
    filters: ConsoleNotificationListFilter,
) -> list[ConsoleNotificationItem]:
    """Filter active notifications by archive visibility, category, unread state, and project.

    Args:
        items: Newest-first notifications loaded from Redis.
        filters: Validated query filter parameters.
    Return:
        Filtered newest-first list of ConsoleNotificationItem records.
    """
    include_archived = bool(filters.include_archived)
    unread_only = bool(filters.unread_only)
    target_project = filters.project_id.strip() if filters.project_id is not None else ""
    matched: list[ConsoleNotificationItem] = []
    for item in items:
        if not include_archived and item.archived:
            continue
        if filters.category is not None and item.category != filters.category:
            continue
        if unread_only and (item.read or item.archived):
            continue
        if target_project and item.project_id != target_project:
            continue
        matched.append(item)
    return matched


def _select_triage_target_ids(
    *,
    active_items: list[ConsoleNotificationItem],
    request: ConsoleNotificationTriageRequest,
) -> list[str]:
    """Resolve ordered candidate notification IDs matching a batch triage selector.

    Args:
        active_items: Current active notifications loaded from Redis.
        request: Validated batch triage request containing ID/category/project selectors.
    Return:
        Deduplicated ordered notification IDs eligible for atomic update.
    """
    explicit_ids = (
        {entry.strip() for entry in request.notification_ids if entry.strip()}
        if request.notification_ids is not None
        else None
    )
    target_project = request.project_id.strip() if request.project_id is not None else ""
    selected: list[str] = []
    for item in active_items:
        if explicit_ids is not None and item.id not in explicit_ids:
            continue
        if request.category is not None and item.category != request.category:
            continue
        if target_project and item.project_id != target_project:
            continue
        selected.append(item.id)
    return selected


def _apply_triage_action_to_item(
    item: ConsoleNotificationItem,
    *,
    action: ConsoleNotificationTriageActionEnum,
) -> ConsoleNotificationItem | None:
    """Compute the next notification state for one triage action, or None if already satisfied.

    Args:
        item: Current persisted ConsoleNotificationItem.
        action: Requested batch triage action.
    Return:
        Updated ConsoleNotificationItem when state changes, else None (idempotent no-op).
    """
    if action == ConsoleNotificationTriageActionEnum.MARK_READ:
        if item.read:
            return None
        return copy_notification_with_state(item=item, read=True, archived=item.archived)
    if action == ConsoleNotificationTriageActionEnum.MARK_UNREAD:
        if not item.read and not item.archived:
            return None
        return copy_notification_with_state(item=item, read=False, archived=False)
    if item.read and item.archived:
        return None
    return copy_notification_with_state(item=item, read=True, archived=True)


async def _triage_items_atomically(
    *,
    namespace: NotificationRecipientNamespace,
    target_ids: list[str],
    action: ConsoleNotificationTriageActionEnum,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
) -> tuple[list[str], int | None, ConsoleNotificationItem | None]:
    """Atomically apply a triage mutation via Redis WATCH/MULTI/EXEC without resurrecting deletes.

    Args:
        namespace: Isolated recipient Redis namespace.
        target_ids: Candidate notification identifiers to update.
        action: Batch triage action to apply.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Bounded Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool.
    Return:
        Tuple ``(affected_ids, committed_revision, last_updated_item)``.
    """
    affected_ids: list[str] = []
    committed_revision: int | None = None
    last_updated: ConsoleNotificationItem | None = None
    async with open_notification_cas_session(
        redis_pool=redis_pool,
        timeout_seconds=timeout_seconds,
        operation_label="batch triage",
    ) as session:
        for item_id in target_ids:
            for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
                done, (updated, revision) = await update_item_on_session(
                    session=session,
                    item_id=item_id,
                    apply=partial(_apply_triage_action_to_item, action=action),
                    now_ms=now_ms,
                    namespace=namespace,
                    operation_label="triage",
                )
                if done:
                    break
            else:
                raise notification_store_unavailable_error(
                    detail="Notification triage conflicted past retry budget"
                )
            if updated is not None:
                affected_ids.append(item_id)
                last_updated, committed_revision = updated, revision
    return (affected_ids, committed_revision, last_updated)


async def _broadcast_triage_event(
    *,
    namespace: NotificationRecipientNamespace,
    committed_revision: int | None,
    last_updated: ConsoleNotificationItem | None,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
) -> None:
    """Broadcast UPDATED over Redis Pub/Sub after durable triage commit so SSE clients converge.

    Args:
        namespace: Isolated recipient Redis namespace.
        committed_revision: Latest durable revision committed by triage, or None on no-op.
        last_updated: Latest updated ConsoleNotificationItem, or None on no-op.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Bounded Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded PUBLISH execution.
    """
    if committed_revision is None or last_updated is None:
        return
    await publish_notification_event(
        namespace=namespace,
        event_kind=ConsoleNotificationEventKindEnum.UPDATED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        item=last_updated,
        deleted_id=None,
    )


class ConsoleNotificationQueryApplication:
    """Read active notifications with Orchestration backfill and U2 category triage filters."""

    def __init__(
        self,
        *,
        orchestration_calling: OrchestrationCalling,
        redis_pool: RedisConnectionPool,
        recipient_id: str,
    ) -> None:
        """Bind Redis endpoint, Orchestration backfill caller, pool, and recipient namespace.

        Args:
            orchestration_calling: Orchestration caller for missed-completion backfill.
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Opaque recipient identifier isolating Redis keys.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling
        self._namespace = build_recipient_namespace(recipient_id=recipient_id)
        self._redis_pool = redis_pool

    async def list_triaged_notifications(
        self,
        *,
        filters: ConsoleNotificationListFilter,
    ) -> ConsoleNotificationListResponse:
        """Read active notifications, backfill missed completions, and apply U2 triage filters.

        Args:
            filters: Validated query parameters filtering category, unread, archive, and project.
        Return:
            ConsoleNotificationListResponse containing matching newest-first items.
        """
        loaded, _revision, redis_connected = await load_reconciled_notification_snapshot(
            namespace=self._namespace,
            orchestration_calling=self._orchestration_calling,
            redis_pool=self._redis_pool,
        )
        items = filter_notification_items(items=loaded, filters=filters) if redis_connected else []
        response = ConsoleNotificationListResponse(
            redisConnected=redis_connected,
            channel=self._namespace.pubsub_channel,
            retentionDays=int(ConsoleNotificationBudgetEnum.RETENTION_DAYS),
            items=items,
        )
        return response


class ConsoleNotificationTriageApplication:
    """Cohesive BFF service for atomic batch notification triage mutations."""

    def __init__(
        self,
        *,
        redis_pool: RedisConnectionPool,
        recipient_id: str,
    ) -> None:
        """Bind Redis endpoint, connection pool, and recipient namespace.

        Args:
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Opaque recipient identifier isolating Redis keys.
        Return:
            None.
        """
        self._namespace = build_recipient_namespace(recipient_id=recipient_id)
        self._redis_pool = redis_pool

    async def apply_triage(
        self,
        *,
        request: ConsoleNotificationTriageRequest,
    ) -> ConsoleNotificationTriageResponse:
        """Execute an idempotent atomic batch triage mutation and return a structured receipt.

        Args:
            request: Validated batch triage action and target selector criteria.
        Return:
            ConsoleNotificationTriageResponse detailing affected IDs, unread count, and revision.
        """
        now_ms = now_epoch_ms()
        timeout = notification_command_timeout_seconds()
        try:
            active_items = await load_active_notification_items(
                namespace=self._namespace,
                now_ms=now_ms,
                redis_pool=self._redis_pool,
            )
        except (OSError, TimeoutError, RedisRespError, ValueError) as error:
            raise notification_store_unavailable_error(
                detail="Notification Redis store is unavailable for batch triage"
            ) from error
        action = ConsoleNotificationTriageActionEnum(request.action)
        target_ids = _select_triage_target_ids(active_items=active_items, request=request)
        affected_ids, committed_rev, last_updated = await _triage_items_atomically(
            namespace=self._namespace,
            target_ids=target_ids,
            action=action,
            now_ms=now_ms,
            timeout_seconds=timeout,
            redis_pool=self._redis_pool,
        )
        await _broadcast_triage_event(
            namespace=self._namespace,
            committed_revision=committed_rev,
            last_updated=last_updated,
            now_ms=now_ms,
            timeout_seconds=timeout,
            redis_pool=self._redis_pool,
        )
        effective_revision = (
            committed_rev
            if committed_rev is not None
            else await read_notification_revision(
                namespace=self._namespace,
                timeout_seconds=timeout,
                redis_pool=self._redis_pool,
            )
        )
        unread = await count_unread_after_mutation(
            namespace=self._namespace,
            now_ms=now_ms,
            redis_pool=self._redis_pool,
        )
        result = ConsoleNotificationTriageResponse(
            ok=True,
            action=action,
            redisConnected=True,
            affectedCount=len(affected_ids),
            affectedIds=affected_ids,
            unreadCount=unread,
            revision=effective_revision,
        )
        return result
