"""Atomic notification persistence, deduplication, and Pub/Sub publish mutations."""

import uuid
from dataclasses import dataclass, replace

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    PublishConsoleNotificationRequest,
)
from app.console.schema.notifications.console_notification_target_normalizer import (
    merge_notification_target,
    normalize_notification_target,
    notification_target_to_dict,
)
from app.console.utils.notification_cas_utils import (
    extract_cas_exec_revision,
    publish_notification_event,
    run_notification_cas_retries,
)
from app.console.utils.notification_key_utils import (
    NotificationPersistOutcome,
    NotificationRecipientNamespace,
    _remaining_ttl_seconds,
    decode_notification_item,
    deterministic_notification_id,
    item_redis_key,
    notification_store_unavailable_error,
    parse_optional_non_negative_int,
    tombstone_redis_key,
)
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTargetModeEnum,
)
from app.shared.redis.redis_pool import PooledRedisSession, RedisConnectionPool

_FUTURE_SKEW_MS = 60_000


@dataclass(frozen=True, slots=True, kw_only=True)
class _NotificationIdentity:
    """Identifiers and timestamp resolved once before the CAS attempts of one publish."""

    notif_id: str
    dedupe_key: str | None
    target_session: str | None
    created_at_ms: int


def build_merged_deduped_item(
    *,
    request: PublishConsoleNotificationRequest,
    notif_id: str,
    clean_dedupe: str | None,
    target_session: str | None,
    effective_created_at_ms: int,
    existing_item: ConsoleNotificationItem | None,
) -> ConsoleNotificationItem:
    """Build a ConsoleNotificationItem preserving read state, original timestamp, and delivery.

    Args:
        request: Incoming publish payload.
        notif_id: Deterministic or generated notification identifier.
        clean_dedupe: Optional stripped deduplication key.
        target_session: Optional normalized target session ID.
        effective_created_at_ms: Authoritative event timestamp in Unix milliseconds.
        existing_item: Existing persisted item when present.
    Return:
        Idempotent ConsoleNotificationItem preserving prior user read state and timestamp.
    """
    preserved_read = existing_item.read if existing_item is not None else False
    preserved_archived = existing_item.archived if existing_item is not None else False
    preserved_native = (
        existing_item.native_delivered or request.native_delivered
        if existing_item is not None
        else request.native_delivered
    )
    if existing_item is not None:
        created_at_ms = (
            min(existing_item.created_at_ms, effective_created_at_ms)
            if request.created_at_ms is not None
            else existing_item.created_at_ms
        )
    else:
        created_at_ms = effective_created_at_ms
    resolved_turn_seq = (
        request.target_turn_seq
        if request.target_turn_seq is not None
        else (existing_item.target_turn_seq if existing_item is not None else None)
    )
    resolved_epoch = (
        request.epoch_number
        if request.epoch_number is not None
        else (existing_item.epoch_number if existing_item is not None else None)
    )
    normalized_target = merge_notification_target(
        category=request.category,
        request_target_mode=request.target_mode,
        existing_target_mode=existing_item.target_mode if existing_item is not None else None,
        request_project_id=request.project_id,
        existing_project_id=existing_item.project_id if existing_item is not None else None,
        request_entity_id=request.entity_id,
        existing_entity_id=existing_item.entity_id if existing_item is not None else None,
        request_node_id=request.node_id,
        existing_node_id=existing_item.node_id if existing_item is not None else None,
        request_event_seq=request.event_seq,
        existing_event_seq=existing_item.event_seq if existing_item is not None else None,
        request_session_id=target_session,
        existing_session_id=existing_item.target_session_id if existing_item is not None else None,
        resolved_turn_seq=resolved_turn_seq,
    )
    target_dict = notification_target_to_dict(target=normalized_target)
    merged = ConsoleNotificationItem(
        id=notif_id,
        title=request.title.strip(),
        body=request.body.strip(),
        category=request.category,
        tone=request.tone,
        createdAtMs=created_at_ms,
        read=preserved_read,
        archived=preserved_archived,
        nativeDelivered=preserved_native,
        targetMode=(
            ConsoleNotificationTargetModeEnum(target_dict["targetMode"])
            if target_dict["targetMode"] is not None
            else None
        ),
        projectId=target_dict["projectId"],
        entityId=target_dict["entityId"],
        nodeId=target_dict["nodeId"],
        eventSeq=target_dict["eventSeq"],
        targetSessionId=target_dict["targetSessionId"],
        targetTurnSeq=target_dict["targetTurnSeq"],
        epochNumber=resolved_epoch,
        dedupeKey=clean_dedupe,
    )
    return merged


def _build_suppressed_item(
    *,
    request: PublishConsoleNotificationRequest,
    notif_id: str,
    clean_dedupe: str | None,
    target_session: str | None,
    created_at_ms: int,
) -> ConsoleNotificationItem:
    """Build a read/suppressed representation returned when tombstones or clear-all block creation.

    Args:
        request: Incoming publish request.
        notif_id: Deterministic notification identifier.
        clean_dedupe: Optional deduplication key.
        target_session: Optional target session identifier.
        created_at_ms: Authoritative timestamp in Unix milliseconds.
    Return:
        Non-persisted suppressed ConsoleNotificationItem.
    """
    normalized_target = normalize_notification_target(
        category=request.category,
        target_mode=request.target_mode,
        project_id=request.project_id,
        entity_id=request.entity_id,
        node_id=request.node_id,
        event_seq=request.event_seq,
        target_session_id=target_session,
        target_turn_seq=request.target_turn_seq,
    )
    target_dict = notification_target_to_dict(target=normalized_target)
    suppressed = ConsoleNotificationItem(
        id=notif_id,
        title=request.title.strip(),
        body=request.body.strip(),
        category=request.category,
        tone=request.tone,
        createdAtMs=created_at_ms,
        read=True,
        archived=False,
        nativeDelivered=True,
        targetMode=(
            ConsoleNotificationTargetModeEnum(target_dict["targetMode"])
            if target_dict["targetMode"] is not None
            else None
        ),
        projectId=target_dict["projectId"],
        entityId=target_dict["entityId"],
        nodeId=target_dict["nodeId"],
        eventSeq=target_dict["eventSeq"],
        targetSessionId=target_dict["targetSessionId"],
        targetTurnSeq=target_dict["targetTurnSeq"],
        epochNumber=request.epoch_number,
        dedupeKey=clean_dedupe,
    )
    return suppressed


def _resolve_effective_created_at_ms(
    *,
    requested_created_at_ms: int | None,
    now_ms: int,
) -> tuple[int, bool]:
    """Validate optional caller timestamp against 3-day retention and future clock skew.

    Args:
        requested_created_at_ms: Optional authoritative completion timestamp in ms.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Tuple ``(effective_created_at_ms, is_expired)``.
    """
    if requested_created_at_ms is None:
        return (now_ms, False)
    cutoff_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    if requested_created_at_ms < cutoff_ms:
        return (requested_created_at_ms, True)
    clamped = min(requested_created_at_ms, now_ms + _FUTURE_SKEW_MS)
    return (clamped, False)


def _suppressed_outcome(
    *,
    request: PublishConsoleNotificationRequest,
    identity: _NotificationIdentity,
) -> NotificationPersistOutcome:
    """Report a publish blocked by expiry, a tombstone, or the clear-all watermark.

    Args:
        request: Incoming publish request.
        identity: Resolved identifiers and timestamp of the notification.
    Return:
        Outcome carrying a non-persisted, already-read item.
    """
    outcome = NotificationPersistOutcome(
        item=_build_suppressed_item(
            request=request,
            notif_id=identity.notif_id,
            clean_dedupe=identity.dedupe_key,
            target_session=identity.target_session,
            created_at_ms=identity.created_at_ms,
        ),
        event_kind=None,
        persisted=False,
        suppressed=True,
        pubsub_published=False,
        committed_revision=None,
    )
    return outcome


async def _persist_on_session(
    *,
    session: PooledRedisSession,
    request: PublishConsoleNotificationRequest,
    identity: _NotificationIdentity,
    now_ms: int,
    namespace: NotificationRecipientNamespace,
) -> tuple[bool, NotificationPersistOutcome | None]:
    """Run one WATCH/MULTI/EXEC publish attempt on an open session.

    Args:
        session: Open Redis session owned by the retry loop.
        request: Validated notification publish payload.
        identity: Resolved identifiers and timestamp of the notification.
        now_ms: Current Unix epoch milliseconds.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        ``(True, outcome)`` when settled, ``(False, None)`` when a concurrent write conflicted.
    """
    item_key = item_redis_key(notification_id=identity.notif_id, namespace=namespace)
    guard_keys = [
        tombstone_redis_key(key_suffix=identity.notif_id, namespace=namespace),
        item_key,
        namespace.cleared_at_key,
    ]
    if identity.dedupe_key is not None:
        guard_keys.append(tombstone_redis_key(key_suffix=identity.dedupe_key, namespace=namespace))
    read_replies = await session.execute_pipeline(
        commands=(
            ("WATCH", *guard_keys, namespace.index_key),
            ("MGET", *guard_keys),
            ("ZSCORE", namespace.index_key, identity.notif_id),
        )
    )
    guards = read_replies[1]
    if not isinstance(guards, list) or len(guards) != len(guard_keys):
        raise notification_store_unavailable_error(
            detail="Notification Redis store returned an invalid MGET response"
        )
    tombstone, raw_item, raw_cleared, *dedupe_tombstone = guards
    existing_item = (
        decode_notification_item(raw_json=raw_item) if isinstance(raw_item, str) else None
    )
    cleared_at_ms = parse_optional_non_negative_int(value=raw_cleared)
    tombstoned = tombstone is not None or any(entry is not None for entry in dedupe_tombstone)
    cleared = (
        existing_item is None
        and cleared_at_ms is not None
        and identity.created_at_ms <= cleared_at_ms
    )
    if tombstoned or cleared:
        await session.execute_command(parts=("UNWATCH",))
        return (True, _suppressed_outcome(request=request, identity=identity))

    merged = build_merged_deduped_item(
        request=request,
        notif_id=identity.notif_id,
        clean_dedupe=identity.dedupe_key,
        target_session=identity.target_session,
        effective_created_at_ms=identity.created_at_ms,
        existing_item=existing_item,
    )
    if existing_item == merged and read_replies[2] is not None:
        await session.execute_command(parts=("UNWATCH",))
        unchanged = NotificationPersistOutcome(
            item=merged,
            event_kind=None,
            persisted=False,
            suppressed=False,
            pubsub_published=False,
            committed_revision=None,
        )
        return (True, unchanged)

    ttl_seconds = _remaining_ttl_seconds(created_at_ms=merged.created_at_ms, now_ms=now_ms)
    cutoff_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    evict_stop = -(int(ConsoleNotificationBudgetEnum.MAX_HISTORY_ITEMS) + 1)
    retention_seconds = int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS)
    tx_replies = await session.execute_pipeline(
        commands=(
            ("MULTI",),
            ("SET", item_key, merged.model_dump_json(by_alias=True), "EX", str(ttl_seconds)),
            ("ZADD", namespace.index_key, str(merged.created_at_ms), merged.id),
            ("ZREMRANGEBYSCORE", namespace.index_key, "-inf", str(cutoff_ms)),
            ("ZREMRANGEBYRANK", namespace.index_key, "0", str(evict_stop)),
            ("ZSCORE", namespace.index_key, merged.id),
            ("EXPIRE", namespace.index_key, str(retention_seconds)),
            ("INCR", namespace.revision_key),
            ("PERSIST", namespace.revision_key),
            ("EXEC",),
        )
    )
    exec_reply = tx_replies[-1]
    if exec_reply is None:
        return (False, None)
    committed_revision = extract_cas_exec_revision(
        exec_reply=exec_reply,
        min_length=8,
        revision_index=6,
        operation_label="publish",
    )
    retained = isinstance(exec_reply, list) and exec_reply[4] is not None
    if not retained:
        await session.execute_command(parts=("DEL", item_key))
    live_kind = (
        ConsoleNotificationEventKindEnum.UPDATED
        if existing_item is not None
        else ConsoleNotificationEventKindEnum.CREATED
    )
    outcome = NotificationPersistOutcome(
        item=merged,
        event_kind=live_kind if retained else None,
        persisted=retained,
        suppressed=not retained,
        pubsub_published=False,
        committed_revision=committed_revision,
    )
    return (True, outcome)


async def persist_notification_atomically(
    *,
    request: PublishConsoleNotificationRequest,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
    publish_pubsub: bool,
) -> NotificationPersistOutcome:
    """Atomically store a notification via WATCH/MULTI/EXEC, then broadcast over Pub/Sub.

    Args:
        request: Validated notification publish payload.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
        publish_pubsub: When True, best-effort PUBLISH after durable EXEC commit.
    Return:
        NotificationPersistOutcome describing commit, suppression, and Pub/Sub delivery.
    """
    clean_dedupe = (
        request.dedupe_key.strip()
        if request.dedupe_key is not None and request.dedupe_key.strip()
        else None
    )
    target_session = (
        request.target_session_id.strip()
        if request.target_session_id is not None and request.target_session_id.strip()
        else None
    )
    effective_created_at_ms, is_expired = _resolve_effective_created_at_ms(
        requested_created_at_ms=request.created_at_ms,
        now_ms=now_ms,
    )
    identity = _NotificationIdentity(
        notif_id=(
            deterministic_notification_id(
                dedupe_key=clean_dedupe,
                recipient_id=namespace.recipient_id,
            )
            if clean_dedupe is not None
            else f"notif-{now_ms}-{uuid.uuid4().hex[:10]}"
        ),
        dedupe_key=clean_dedupe,
        target_session=target_session,
        created_at_ms=effective_created_at_ms,
    )
    if is_expired:
        return _suppressed_outcome(request=request, identity=identity)

    async def _attempt(
        session: PooledRedisSession,
    ) -> tuple[bool, NotificationPersistOutcome | None]:
        return await _persist_on_session(
            session=session,
            request=request,
            identity=identity,
            now_ms=now_ms,
            namespace=namespace,
        )

    outcome = await run_notification_cas_retries(
        redis_pool=redis_pool,
        timeout_seconds=timeout_seconds,
        operation_label="publish",
        attempt_fn=_attempt,
    )
    if outcome is None:
        raise notification_store_unavailable_error(
            detail="Notification Redis commit did not produce a persisted item"
        )
    if not publish_pubsub or outcome.event_kind is None or outcome.committed_revision is None:
        return outcome
    pubsub_published = await publish_notification_event(
        namespace=namespace,
        event_kind=outcome.event_kind,
        revision=outcome.committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        item=outcome.item,
        deleted_id=None,
    )
    return replace(outcome, pubsub_published=pubsub_published)


async def publish_notification_with_dedupe(
    *,
    request: PublishConsoleNotificationRequest,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
) -> ConsoleNotificationItem:
    """Atomically persist a notification with dedupeKey idempotency and tombstone/clear-all guard.

    Args:
        request: Validated notification publish request.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        Created, merged, or tombstone-suppressed ConsoleNotificationItem.
    """
    outcome = await persist_notification_atomically(
        request=request,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        namespace=namespace,
        publish_pubsub=True,
    )
    return outcome.item
