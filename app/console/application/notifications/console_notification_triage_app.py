"""U2 category filtering and atomic batch triage application for Console notifications."""

from __future__ import annotations

from app.console.application.notifications.console_notification_app import (
    count_unread_after_mutation,
    load_active_notification_items,
    load_reconciled_notification_snapshot,
    notification_command_timeout_seconds,
)
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
    ConsoleNotificationPubSubEvent,
)
from app.console.schema.notifications.console_notification_triage_schema import (
    ConsoleNotificationListFilter,
    ConsoleNotificationTriageRequest,
    ConsoleNotificationTriageResponse,
)
from app.console.utils.notification_cas_utils import (
    publish_pubsub_event_best_effort,
    read_notification_revision,
)
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
    decode_notification_item,
    item_redis_key,
    notification_store_unavailable_error,
    parse_optional_non_negative_int,
    remaining_notification_ttl_ms,
    tombstone_redis_key,
)
from app.console.utils.redis_resp_client import (
    RedisEndpoint,
    RedisRespError,
    open_redis_session,
    parse_redis_endpoint,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTargetModeEnum,
    ConsoleNotificationToneEnum,
    ConsoleNotificationTriageActionEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool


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


def _clone_item_with_triage_state(
    *,
    item: ConsoleNotificationItem,
    read: bool,
    archived: bool,
) -> ConsoleNotificationItem:
    """Build a strictly validated ConsoleNotificationItem with updated triage state.

    Args:
        item: Existing persisted ConsoleNotificationItem.
        read: Next read boolean flag.
        archived: Next archived boolean flag.
    Return:
        Strictly validated ConsoleNotificationItem reflecting the triage update.
    """
    updated = ConsoleNotificationItem(
        id=item.id,
        title=item.title,
        body=item.body,
        category=ConsoleNotificationCategoryEnum(item.category),
        tone=ConsoleNotificationToneEnum(item.tone),
        createdAtMs=item.created_at_ms,
        read=read,
        archived=archived,
        nativeDelivered=item.native_delivered,
        targetMode=(
            ConsoleNotificationTargetModeEnum(item.target_mode)
            if item.target_mode is not None
            else None
        ),
        projectId=item.project_id,
        entityId=item.entity_id,
        nodeId=item.node_id,
        eventSeq=item.event_seq,
        targetSessionId=item.target_session_id,
        targetTurnSeq=item.target_turn_seq,
        epochNumber=item.epoch_number,
        dedupeKey=item.dedupe_key,
    )
    return updated


def _apply_triage_action_to_item(
    *,
    item: ConsoleNotificationItem,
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
        return _clone_item_with_triage_state(item=item, read=True, archived=item.archived)
    if action == ConsoleNotificationTriageActionEnum.MARK_UNREAD:
        if not item.read and not item.archived:
            return None
        return _clone_item_with_triage_state(item=item, read=False, archived=False)
    if item.read and item.archived:
        return None
    return _clone_item_with_triage_state(item=item, read=True, archived=True)


async def _triage_items_atomically(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    target_ids: list[str],
    action: ConsoleNotificationTriageActionEnum,
    now_ms: int,
    timeout_seconds: float,
) -> tuple[list[str], int | None, ConsoleNotificationItem | None]:
    """Atomically apply a triage mutation via Redis WATCH/MULTI/EXEC without resurrecting deletes.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        target_ids: Candidate notification identifiers to update.
        action: Batch triage action to apply.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Bounded Redis socket command timeout.
    Return:
        Tuple ``(affected_ids, committed_revision, last_updated_item)``.
    """
    affected_ids: list[str] = []
    committed_revision: int | None = None
    last_updated: ConsoleNotificationItem | None = None
    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable for batch triage"
        ) from error

    try:
        for item_id in target_ids:
            item_key = item_redis_key(notification_id=item_id, namespace=namespace)
            tomb_key = tombstone_redis_key(key_suffix=item_id, namespace=namespace)
            for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
                read_replies = await session.execute_pipeline(
                    commands=(
                        ("WATCH", item_key, tomb_key),
                        ("MGET", item_key, tomb_key),
                    )
                )
                mget_frame = read_replies[1] if len(read_replies) >= 2 else None
                if not isinstance(mget_frame, list) or len(mget_frame) < 2:
                    await session.execute_command(parts=("UNWATCH",))
                    break
                raw_item, tomb_val = mget_frame[0], mget_frame[1]
                decoded = (
                    decode_notification_item(raw_json=raw_item)
                    if isinstance(raw_item, str)
                    else None
                )
                if tomb_val is not None or decoded is None:
                    await session.execute_command(parts=("UNWATCH",))
                    break
                candidate = _apply_triage_action_to_item(item=decoded, action=action)
                if candidate is None:
                    await session.execute_command(parts=("UNWATCH",))
                    break
                ttl_ms = str(
                    remaining_notification_ttl_ms(
                        created_at_ms=decoded.created_at_ms,
                        now_ms=now_ms,
                    )
                )
                tx_replies = await session.execute_pipeline(
                    commands=(
                        ("MULTI",),
                        ("SET", item_key, candidate.model_dump_json(by_alias=True), "PX", ttl_ms),
                        ("INCR", namespace.revision_key),
                        ("PERSIST", namespace.revision_key),
                        ("EXEC",),
                    )
                )
                exec_reply = tx_replies[-1] if tx_replies else None
                if exec_reply is None:
                    continue
                if not isinstance(exec_reply, list) or len(exec_reply) < 2:
                    raise notification_store_unavailable_error(
                        detail="Notification triage transaction returned an invalid commit"
                    )
                parsed_rev = parse_optional_non_negative_int(value=exec_reply[1])
                if parsed_rev is None:
                    raise notification_store_unavailable_error(
                        detail="Notification triage transaction returned no commit revision"
                    )
                committed_revision = parsed_rev
                last_updated = candidate
                affected_ids.append(item_id)
                break
            else:
                raise notification_store_unavailable_error(
                    detail="Notification triage conflicted past retry budget"
                )
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification batch triage failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    return (affected_ids, committed_revision, last_updated)


async def _broadcast_triage_event(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    committed_revision: int | None,
    last_updated: ConsoleNotificationItem | None,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
) -> None:
    """Broadcast UPDATED over Redis Pub/Sub after durable triage commit so SSE clients converge.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        committed_revision: Latest durable revision committed by triage, or None on no-op.
        last_updated: Latest updated ConsoleNotificationItem, or None on no-op.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Bounded Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded PUBLISH execution.
    Return:
        None.
    """
    if committed_revision is None or last_updated is None:
        return
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.UPDATED,
        revision=committed_revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=last_updated,
        items=None,
        deletedId=None,
    )
    await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=namespace.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
    )


class ConsoleNotificationQueryApplication:
    """Read active notifications with Orchestration backfill and U2 category triage filters."""

    def __init__(
        self,
        *,
        redis_url: str,
        orchestration_calling: OrchestrationCalling,
        redis_pool: RedisConnectionPool,
        recipient_id: str | None = None,
    ) -> None:
        """Bind Redis endpoint, Orchestration backfill caller, pool, and recipient namespace.

        Args:
            redis_url: Validated redis:// endpoint string.
            orchestration_calling: Orchestration caller for missed-completion backfill.
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Optional opaque recipient identifier isolating Redis keys.
        Return:
            None.
        """
        self._endpoint = parse_redis_endpoint(redis_url=redis_url)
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
            endpoint=self._endpoint,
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
        redis_url: str,
        redis_pool: RedisConnectionPool,
        recipient_id: str | None = None,
    ) -> None:
        """Bind Redis endpoint, connection pool, and recipient namespace.

        Args:
            redis_url: Validated redis:// endpoint string.
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Optional opaque recipient identifier isolating Redis keys.
        Return:
            None.
        """
        self._endpoint = parse_redis_endpoint(redis_url=redis_url)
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
                endpoint=self._endpoint,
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
            endpoint=self._endpoint,
            namespace=self._namespace,
            target_ids=target_ids,
            action=action,
            now_ms=now_ms,
            timeout_seconds=timeout,
        )
        await _broadcast_triage_event(
            endpoint=self._endpoint,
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
                endpoint=self._endpoint,
                namespace=self._namespace,
                timeout_seconds=timeout,
                redis_pool=self._redis_pool,
            )
        )
        unread = await count_unread_after_mutation(
            endpoint=self._endpoint,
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
