"""Atomic notification persistence, deduplication, and Pub/Sub publish mutations."""

import uuid

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationPubSubEvent,
    PublishConsoleNotificationRequest,
)
from app.console.schema.notifications.console_notification_target_normalizer import (
    merge_notification_target,
    normalize_notification_target,
    notification_target_to_dict,
)
from app.console.utils.notification_cas_utils import publish_pubsub_event_best_effort
from app.console.utils.notification_key_utils import (
    NotificationPersistOutcome,
    NotificationRecipientNamespace,
    _remaining_ttl_seconds,
    build_recipient_namespace,
    decode_notification_item,
    deterministic_notification_id,
    item_redis_key,
    notification_store_unavailable_error,
    parse_optional_non_negative_int,
    tombstone_redis_key,
)
from app.console.utils.redis_resp_client import (
    RedisEndpoint,
    RedisRespError,
    open_redis_session,
)
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTargetModeEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_FUTURE_SKEW_MS = 60_000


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


async def persist_notification_atomically(
    *,
    endpoint: RedisEndpoint,
    request: PublishConsoleNotificationRequest,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
    publish_pubsub: bool = True,
) -> NotificationPersistOutcome:
    """Atomically store a notification via WATCH/MULTI/EXEC, then broadcast over Pub/Sub.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        request: Validated notification publish payload.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        namespace: Optional recipient namespace isolating keys and Pub/Sub channel.
        publish_pubsub: When True, best-effort PUBLISH after durable EXEC commit.
    Return:
        NotificationPersistOutcome describing commit, suppression, and Pub/Sub delivery.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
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
    notif_id = (
        deterministic_notification_id(
            dedupe_key=clean_dedupe,
            recipient_id=resolved_ns.recipient_id,
        )
        if clean_dedupe is not None
        else f"notif-{now_ms}-{uuid.uuid4().hex[:10]}"
    )
    effective_created_at_ms, is_expired = _resolve_effective_created_at_ms(
        requested_created_at_ms=request.created_at_ms,
        now_ms=now_ms,
    )
    if is_expired:
        suppressed = _build_suppressed_item(
            request=request,
            notif_id=notif_id,
            clean_dedupe=clean_dedupe,
            target_session=target_session,
            created_at_ms=effective_created_at_ms,
        )
        return NotificationPersistOutcome(
            item=suppressed,
            event_kind=None,
            persisted=False,
            suppressed=True,
            pubsub_published=False,
            committed_revision=None,
        )

    item_key = item_redis_key(notification_id=notif_id, namespace=resolved_ns)
    tomb_id_key = tombstone_redis_key(key_suffix=notif_id, namespace=resolved_ns)
    tomb_dedupe_key = (
        tombstone_redis_key(key_suffix=clean_dedupe, namespace=resolved_ns)
        if clean_dedupe is not None
        else None
    )
    cutoff_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    retention_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))
    evict_stop = str(-(int(ConsoleNotificationBudgetEnum.MAX_HISTORY_ITEMS) + 1))

    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable before commit"
        ) from error

    committed_item: ConsoleNotificationItem | None = None
    event_kind: ConsoleNotificationEventKindEnum | None = None
    persisted = False
    suppressed_flag = False
    committed_revision: int | None = None

    try:
        for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
            watch_keys: list[str] = [
                tomb_id_key,
                item_key,
                resolved_ns.cleared_at_key,
                resolved_ns.index_key,
            ]
            mget_keys: list[str] = [tomb_id_key, item_key, resolved_ns.cleared_at_key]
            if tomb_dedupe_key is not None:
                watch_keys.append(tomb_dedupe_key)
                mget_keys.append(tomb_dedupe_key)

            read_replies = await session.execute_pipeline(
                commands=(
                    ("WATCH", *watch_keys),
                    ("MGET", *mget_keys),
                    ("ZSCORE", resolved_ns.index_key, notif_id),
                )
            )
            mget_frame = read_replies[1] if len(read_replies) >= 2 else None
            in_index_score = read_replies[2] if len(read_replies) >= 3 else None
            if not isinstance(mget_frame, list) or len(mget_frame) < 3:
                await session.execute_command(parts=("UNWATCH",))
                raise notification_store_unavailable_error(
                    detail="Notification Redis store returned an invalid MGET response"
                )

            tomb_id_val = mget_frame[0]
            raw_item = mget_frame[1]
            raw_cleared = mget_frame[2]
            tomb_dedupe_val = mget_frame[3] if len(mget_frame) >= 4 else None
            if tomb_id_val is not None or tomb_dedupe_val is not None:
                await session.execute_command(parts=("UNWATCH",))
                committed_item = _build_suppressed_item(
                    request=request,
                    notif_id=notif_id,
                    clean_dedupe=clean_dedupe,
                    target_session=target_session,
                    created_at_ms=effective_created_at_ms,
                )
                suppressed_flag = True
                break

            existing_item = (
                decode_notification_item(raw_json=raw_item) if isinstance(raw_item, str) else None
            )
            cleared_at_ms = parse_optional_non_negative_int(value=raw_cleared)
            if (
                existing_item is None
                and cleared_at_ms is not None
                and effective_created_at_ms <= cleared_at_ms
            ):
                await session.execute_command(parts=("UNWATCH",))
                committed_item = _build_suppressed_item(
                    request=request,
                    notif_id=notif_id,
                    clean_dedupe=clean_dedupe,
                    target_session=target_session,
                    created_at_ms=effective_created_at_ms,
                )
                suppressed_flag = True
                break

            merged = build_merged_deduped_item(
                request=request,
                notif_id=notif_id,
                clean_dedupe=clean_dedupe,
                target_session=target_session,
                effective_created_at_ms=effective_created_at_ms,
                existing_item=existing_item,
            )
            if existing_item is not None and existing_item == merged and in_index_score is not None:
                await session.execute_command(parts=("UNWATCH",))
                committed_item = existing_item
                persisted = False
                event_kind = None
                break

            remaining_sec = str(
                _remaining_ttl_seconds(created_at_ms=merged.created_at_ms, now_ms=now_ms)
            )
            tx_replies = await session.execute_pipeline(
                commands=(
                    ("MULTI",),
                    ("SET", item_key, merged.model_dump_json(by_alias=True), "EX", remaining_sec),
                    ("ZADD", resolved_ns.index_key, str(merged.created_at_ms), merged.id),
                    ("ZREMRANGEBYSCORE", resolved_ns.index_key, "-inf", str(cutoff_ms)),
                    ("ZREMRANGEBYRANK", resolved_ns.index_key, "0", evict_stop),
                    ("ZSCORE", resolved_ns.index_key, merged.id),
                    ("EXPIRE", resolved_ns.index_key, retention_sec),
                    ("INCR", resolved_ns.revision_key),
                    ("PERSIST", resolved_ns.revision_key),
                    ("EXEC",),
                )
            )
            exec_reply = tx_replies[-1] if tx_replies else None
            if exec_reply is None:
                continue
            if not isinstance(exec_reply, list) or len(exec_reply) < 8:
                raise notification_store_unavailable_error(
                    detail="Notification Redis transaction failed to commit"
                )
            retained_score = exec_reply[4]
            committed_revision = parse_optional_non_negative_int(value=exec_reply[6])
            if committed_revision is None:
                raise notification_store_unavailable_error(
                    detail="Notification Redis transaction returned no commit revision"
                )
            if retained_score is None:
                await session.execute_command(parts=("DEL", item_key))
                committed_item = merged
                persisted = False
                suppressed_flag = True
                event_kind = None
                break

            committed_item = merged
            persisted = True
            event_kind = (
                ConsoleNotificationEventKindEnum.UPDATED
                if existing_item is not None
                else ConsoleNotificationEventKindEnum.CREATED
            )
            break
        else:
            raise notification_store_unavailable_error(
                detail="Notification Redis transaction conflicted past retry budget"
            )
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis write failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    if committed_item is None:
        raise notification_store_unavailable_error(
            detail="Notification Redis commit did not produce a persisted item"
        )
    pubsub_published = False
    if publish_pubsub and persisted and event_kind is not None:
        if committed_revision is None:
            raise notification_store_unavailable_error(
                detail="Notification Redis commit revision was not retained"
            )
        event = ConsoleNotificationPubSubEvent(
            kind=event_kind,
            revision=committed_revision,
            timestampMs=now_ms,
            redisConnected=True,
            item=committed_item,
            items=None,
            deletedId=None,
        )
        pubsub_published = await publish_pubsub_event_best_effort(
            endpoint=endpoint,
            channel=resolved_ns.pubsub_channel,
            event=event,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
        )

    outcome = NotificationPersistOutcome(
        item=committed_item,
        event_kind=event_kind,
        persisted=persisted,
        suppressed=suppressed_flag,
        pubsub_published=pubsub_published,
        committed_revision=committed_revision,
    )
    return outcome


async def publish_notification_with_dedupe(
    *,
    endpoint: RedisEndpoint,
    request: PublishConsoleNotificationRequest,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
) -> ConsoleNotificationItem:
    """Atomically persist a notification with dedupeKey idempotency and tombstone/clear-all guard.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        request: Validated notification publish request.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded Pub/Sub publish.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        Created, merged, or tombstone-suppressed ConsoleNotificationItem.
    """
    outcome = await persist_notification_atomically(
        endpoint=endpoint,
        request=request,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        namespace=namespace,
        publish_pubsub=True,
    )
    return outcome.item
