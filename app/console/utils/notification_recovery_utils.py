"""Atomic Redis CAS storage, recipient scoping, deduplication, and 3-day tombstone helpers."""

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass

from fastapi import status

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationPubSubEvent,
    PublishConsoleNotificationRequest,
)
from app.console.schema.notifications.console_notification_target_normalizer import (
    merge_notification_target,
    normalize_legacy_notification_json_object,
    normalize_notification_target,
)
from app.console.utils.json_field_utils import as_json_object
from app.console.utils.redis_resp_client import (
    RedisEndpoint,
    RedisRespError,
    RespValue,
    execute_redis_pipeline,
    open_redis_session,
)
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationRedisEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_LOGGER = logging.getLogger(__name__)
_FUTURE_SKEW_MS = 60_000


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationRecipientNamespace:
    """Isolated Redis keyspace and Pub/Sub channel bound to one recipient scope."""

    recipient_id: str | None
    index_key: str
    item_key_prefix: str
    tombstone_key_prefix: str
    cleared_at_key: str
    revision_key: str
    pubsub_channel: str


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationPersistOutcome:
    """Result of an atomic notification write separating durable commit from Pub/Sub fan-out."""

    item: ConsoleNotificationItem
    event_kind: ConsoleNotificationEventKindEnum | None
    persisted: bool
    suppressed: bool
    pubsub_published: bool
    committed_revision: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationItemStoreState:
    """Observed Redis durability state for one notification ID and optional dedupeKey."""

    tombstoned: bool
    cleared_at_ms: int | None
    item: ConsoleNotificationItem | None


def notification_store_unavailable_error(*, detail: str) -> BaseExcept:
    """Build a retryable 503 BaseExcept when Redis fails before durable commit.

    Args:
        detail: Sanitized diagnostic explanation for the caller.
    Return:
        Retryable BaseExcept carrying HTTP 503 status.
    """
    error = BaseExcept(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        code="NOTIFICATION_STORE_UNAVAILABLE",
        message=detail,
        retryable=True,
    )
    return error


def local_notification_recipient_id() -> str:
    """Return a stable Redis recipient scope for the local OS account.

    Args:
        None.
    Return:
        Stable ``osuid-{uid}`` namespace independent of API credential rotation.
    """
    recipient_id = f"osuid-{os.getuid()}"
    return recipient_id


def build_recipient_namespace(
    *,
    recipient_id: str | None = None,
) -> NotificationRecipientNamespace:
    """Construct canonical Redis key prefixes and channel name for one recipient scope.

    Args:
        recipient_id: Optional opaque recipient identifier; None selects default local scope.
    Return:
        Immutable NotificationRecipientNamespace isolating keys and Pub/Sub channel.
    """
    cleaned = (
        recipient_id.strip()
        if recipient_id is not None and recipient_id.strip()
        else local_notification_recipient_id()
    )
    base_prefix = f"{ConsoleNotificationRedisEnum.RECIPIENT_PREFIX.value}{cleaned}:"
    scoped_ns = NotificationRecipientNamespace(
        recipient_id=cleaned,
        index_key=f"{base_prefix}index",
        item_key_prefix=f"{base_prefix}item:",
        tombstone_key_prefix=f"{base_prefix}tombstone:",
        cleared_at_key=f"{base_prefix}cleared_at",
        revision_key=f"{base_prefix}rev",
        pubsub_channel=f"{ConsoleNotificationRedisEnum.PUBSUB_CHANNEL.value}:{cleaned}",
    )
    return scoped_ns


def deterministic_notification_id(
    *,
    dedupe_key: str,
    recipient_id: str | None = None,
) -> str:
    """Derive a stable notification identifier for one recipient scope and deduplication key.

    Args:
        dedupe_key: Normalized deduplication key.
        recipient_id: Optional opaque recipient identifier for shared-service isolation.
    Return:
        Canonical ``notif-{sha256[:16]}`` identifier.
    """
    cleaned_recipient = (
        recipient_id.strip() if recipient_id is not None and recipient_id.strip() else None
    )
    material = f"{cleaned_recipient}:{dedupe_key}" if cleaned_recipient is not None else dedupe_key
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    notif_id = f"notif-{digest}"
    return notif_id


def tombstone_redis_key(
    *,
    key_suffix: str,
    namespace: NotificationRecipientNamespace | None = None,
) -> str:
    """Format the Redis 3-day tombstone key protecting deleted/cleared notifications.

    Args:
        key_suffix: Notification ID or deduplication key.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        Full Redis tombstone key.
    """
    prefix = (
        namespace.tombstone_key_prefix
        if namespace is not None
        else ConsoleNotificationRedisEnum.TOMBSTONE_KEY_PREFIX.value
    )
    full_key = f"{prefix}{key_suffix}"
    return full_key


def item_redis_key(
    *,
    notification_id: str,
    namespace: NotificationRecipientNamespace | None = None,
) -> str:
    """Format the canonical Redis item key for one stored notification.

    Args:
        notification_id: Notification identifier.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        Full Redis item key.
    """
    prefix = (
        namespace.item_key_prefix
        if namespace is not None
        else ConsoleNotificationRedisEnum.ITEM_KEY_PREFIX.value
    )
    full_key = f"{prefix}{notification_id}"
    return full_key


def parse_optional_non_negative_int(*, value: RespValue) -> int | None:
    """Parse a Redis string/int scalar into a non-negative int or None.

    Args:
        value: Raw decoded RESP scalar.
    Return:
        Parsed non-negative integer, or None when absent or malformed.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            return int(cleaned)
    return None


def remaining_notification_ttl_ms(*, created_at_ms: int, now_ms: int) -> int:
    """Compute remaining 3-day retention TTL in milliseconds (at least 1000ms).

    Args:
        created_at_ms: Item creation timestamp in milliseconds.
        now_ms: Current timestamp in milliseconds.
    Return:
        Positive remaining TTL in milliseconds.
    """
    remaining = int(ConsoleNotificationBudgetEnum.RETENTION_MS) - max(0, now_ms - created_at_ms)
    bounded = max(1_000, min(int(ConsoleNotificationBudgetEnum.RETENTION_MS), remaining))
    return bounded


def _remaining_ttl_seconds(*, created_at_ms: int, now_ms: int) -> int:
    """Compute remaining 3-day retention TTL in whole seconds (clamped to 1..RETENTION_SECONDS).

    Args:
        created_at_ms: Item creation timestamp in milliseconds.
        now_ms: Current timestamp in milliseconds.
    Return:
        Positive remaining TTL in seconds.
    """
    retention_ms = int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    retention_sec = int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS)
    remaining = (created_at_ms + retention_ms - now_ms) // 1_000
    bounded = max(1, min(retention_sec, remaining))
    return bounded


def decode_notification_item(*, raw_json: str) -> ConsoleNotificationItem | None:
    """Decode and validate one Redis notification item JSON string safely.

    Args:
        raw_json: Stored UTF-8 JSON payload.
    Return:
        Validated ConsoleNotificationItem or None when invalid.
    """
    try:
        parsed = ConsoleNotificationItem.model_validate_json(raw_json)
        return parsed
    except ValueError:
        pass
    try:
        decoded_raw = json.loads(raw_json)
    except ValueError:
        return None
    obj = as_json_object(value=decoded_raw)
    if obj is None:
        return None
    normalized = normalize_legacy_notification_json_object(raw_object=obj)
    if normalized is None:
        return None
    try:
        parsed_legacy = ConsoleNotificationItem.model_validate_json(json.dumps(normalized))
    except ValueError:
        return None
    return parsed_legacy


async def read_notification_revision(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool | None = None,
) -> int:
    """Read the monotonic durable mutation revision for one recipient namespace.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Optional shared RedisConnectionPool for socket reuse.
    Return:
        Non-negative integer revision (0 when key does not exist).
    """
    replies = await execute_redis_pipeline(
        endpoint=endpoint,
        commands=(("GET", namespace.revision_key),),
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
    )
    raw_value = replies[0] if replies else None
    parsed = parse_optional_non_negative_int(value=raw_value)
    revision = parsed if parsed is not None else 0
    return revision


async def load_item_store_state(
    *,
    endpoint: RedisEndpoint,
    notif_id: str,
    dedupe_key: str | None,
    namespace: NotificationRecipientNamespace,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool | None = None,
) -> NotificationItemStoreState:
    """Read tombstone, clear-all watermark, and item durability state in one Redis round-trip.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        notif_id: Notification identifier.
        dedupe_key: Optional deduplication key.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Optional shared RedisConnectionPool for socket reuse.
    Return:
        NotificationItemStoreState snapshot from Redis.
    """
    keys: list[str] = [
        tombstone_redis_key(key_suffix=notif_id, namespace=namespace),
        item_redis_key(notification_id=notif_id, namespace=namespace),
        namespace.cleared_at_key,
    ]
    if dedupe_key is not None:
        keys.append(tombstone_redis_key(key_suffix=dedupe_key, namespace=namespace))
    replies = await execute_redis_pipeline(
        endpoint=endpoint,
        commands=(("MGET", *keys),),
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
    )
    first_reply = replies[0] if replies else None
    if not isinstance(first_reply, list) or len(first_reply) < 3:
        return NotificationItemStoreState(tombstoned=False, cleared_at_ms=None, item=None)
    tomb_id = first_reply[0]
    raw_item = first_reply[1]
    raw_cleared = first_reply[2]
    tomb_dedupe = first_reply[3] if len(first_reply) >= 4 else None
    state = NotificationItemStoreState(
        tombstoned=(tomb_id is not None or tomb_dedupe is not None),
        cleared_at_ms=parse_optional_non_negative_int(value=raw_cleared),
        item=decode_notification_item(raw_json=raw_item) if isinstance(raw_item, str) else None,
    )
    return state


async def publish_pubsub_event_best_effort(
    *,
    endpoint: RedisEndpoint,
    channel: str,
    event: ConsoleNotificationPubSubEvent,
    timeout_seconds: float,
) -> bool:
    """Publish a notification Pub/Sub event after durable Redis commit with 1 bounded retry.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        channel: Target recipient Pub/Sub channel.
        event: Typed notification lifecycle event envelope.
        timeout_seconds: Redis socket command timeout.
    Return:
        True when Redis PUBLISH succeeded; False when Pub/Sub failed after durable commit.
    """
    payload = event.model_dump_json(by_alias=True)
    for _attempt in range(2):
        try:
            await execute_redis_pipeline(
                endpoint=endpoint,
                commands=(("PUBLISH", channel, payload),),
                timeout_seconds=timeout_seconds,
            )
            return True
        except OSError, TimeoutError, RedisRespError, ValueError, Exception:
            _LOGGER.debug(
                "Retrying Redis notification PUBLISH on %s after transient error", channel
            )
            continue
    _LOGGER.warning(
        "Redis durable notification commit succeeded but Pub/Sub PUBLISH failed on %s",
        channel,
    )
    return False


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
        targetMode=normalized_target.target_mode,
        projectId=normalized_target.project_id,
        entityId=normalized_target.entity_id,
        nodeId=normalized_target.node_id,
        eventSeq=normalized_target.event_seq,
        targetSessionId=normalized_target.target_session_id,
        targetTurnSeq=normalized_target.target_turn_seq,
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
        targetMode=normalized_target.target_mode,
        projectId=normalized_target.project_id,
        entityId=normalized_target.entity_id,
        nodeId=normalized_target.node_id,
        eventSeq=normalized_target.event_seq,
        targetSessionId=normalized_target.target_session_id,
        targetTurnSeq=normalized_target.target_turn_seq,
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
    namespace: NotificationRecipientNamespace | None = None,
    publish_pubsub: bool = True,
) -> NotificationPersistOutcome:
    """Atomically store a notification via WATCH/MULTI/EXEC, then broadcast over Pub/Sub.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        request: Validated notification publish payload.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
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
    namespace: NotificationRecipientNamespace | None = None,
) -> ConsoleNotificationItem:
    """Atomically persist a notification with dedupeKey idempotency and tombstone/clear-all guard.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        request: Validated notification publish request.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        Created, merged, or tombstone-suppressed ConsoleNotificationItem.
    """
    outcome = await persist_notification_atomically(
        endpoint=endpoint,
        request=request,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        namespace=namespace,
        publish_pubsub=True,
    )
    return outcome.item


async def mark_single_item_read_atomically(
    *,
    endpoint: RedisEndpoint,
    notification_id: str,
    now_ms: int,
    timeout_seconds: float,
    namespace: NotificationRecipientNamespace | None = None,
) -> bool:
    """Atomically mark one stored notification read without resurrecting a deleted item.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        notification_id: Notification ID to mark read.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        True when an unread item was updated; False when absent, tombstoned, or already read.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    item_key = item_redis_key(notification_id=notification_id, namespace=resolved_ns)
    tomb_key = tombstone_redis_key(key_suffix=notification_id, namespace=resolved_ns)

    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable for mark-read"
        ) from error

    updated_item: ConsoleNotificationItem | None = None
    committed_revision: int | None = None
    try:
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
                return False
            raw_item, tomb_val = mget_frame[0], mget_frame[1]
            decoded = (
                decode_notification_item(raw_json=raw_item) if isinstance(raw_item, str) else None
            )
            if tomb_val is not None or decoded is None or decoded.read:
                await session.execute_command(parts=("UNWATCH",))
                return False

            candidate = decoded.model_copy(update={"read": True})
            ttl_ms = str(
                remaining_notification_ttl_ms(created_at_ms=decoded.created_at_ms, now_ms=now_ms)
            )
            tx_replies = await session.execute_pipeline(
                commands=(
                    ("MULTI",),
                    ("SET", item_key, candidate.model_dump_json(by_alias=True), "PX", ttl_ms),
                    ("INCR", resolved_ns.revision_key),
                    ("PERSIST", resolved_ns.revision_key),
                    ("EXEC",),
                )
            )
            exec_reply = tx_replies[-1] if tx_replies else None
            if exec_reply is None:
                continue
            if not isinstance(exec_reply, list) or len(exec_reply) < 2:
                raise notification_store_unavailable_error(
                    detail="Notification mark-read transaction returned an invalid commit"
                )
            committed_revision = parse_optional_non_negative_int(value=exec_reply[1])
            if committed_revision is None:
                raise notification_store_unavailable_error(
                    detail="Notification mark-read transaction returned no commit revision"
                )
            updated_item = candidate
            break
        else:
            raise notification_store_unavailable_error(
                detail="Notification mark-read conflicted past retry budget"
            )
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification mark-read failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    if updated_item is None:
        return False
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification mark-read commit revision was not retained"
        )

    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.UPDATED,
        revision=committed_revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=updated_item,
        items=None,
        deletedId=None,
    )
    await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=resolved_ns.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
    )
    return True


async def mark_all_unread_atomically(
    *,
    endpoint: RedisEndpoint,
    active_ids: list[str],
    now_ms: int,
    timeout_seconds: float,
    namespace: NotificationRecipientNamespace | None = None,
) -> int:
    """Atomically mark every active unread item read without resurrecting concurrent deletes.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        active_ids: Ordered notification IDs currently present in the recipient index.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        Remaining unread notification count (0 when completed).
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    committed_revision: int | None = None
    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable for mark-all-read"
        ) from error

    try:
        for item_id in active_ids:
            item_key = item_redis_key(notification_id=item_id, namespace=resolved_ns)
            tomb_key = tombstone_redis_key(key_suffix=item_id, namespace=resolved_ns)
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
                if tomb_val is not None or decoded is None or decoded.read:
                    await session.execute_command(parts=("UNWATCH",))
                    break
                candidate = decoded.model_copy(update={"read": True})
                ttl_ms = str(
                    remaining_notification_ttl_ms(
                        created_at_ms=decoded.created_at_ms, now_ms=now_ms
                    )
                )
                tx_replies = await session.execute_pipeline(
                    commands=(
                        ("MULTI",),
                        ("SET", item_key, candidate.model_dump_json(by_alias=True), "PX", ttl_ms),
                        ("INCR", resolved_ns.revision_key),
                        ("PERSIST", resolved_ns.revision_key),
                        ("EXEC",),
                    )
                )
                exec_reply = tx_replies[-1] if tx_replies else None
                if exec_reply is None:
                    continue
                if not isinstance(exec_reply, list) or len(exec_reply) < 2:
                    raise notification_store_unavailable_error(
                        detail="Notification mark-all-read transaction returned an invalid commit"
                    )
                committed_revision = parse_optional_non_negative_int(value=exec_reply[1])
                if committed_revision is None:
                    raise notification_store_unavailable_error(
                        detail="Notification mark-all-read transaction returned no commit revision"
                    )
                break
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification mark-all-read failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    if committed_revision is None:
        return 0
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.READ_ALL,
        revision=committed_revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=None,
        items=None,
        deletedId=None,
    )
    await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=resolved_ns.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
    )
    return 0


async def delete_notification_with_tombstone(
    *,
    endpoint: RedisEndpoint,
    cleaned_id: str,
    now_ms: int,
    timeout_seconds: float,
    namespace: NotificationRecipientNamespace | None = None,
) -> None:
    """Atomically delete one notification, persist 3-day tombstones, and broadcast DELETED.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        cleaned_id: Stripped notification identifier.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        None.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))
    item_key = item_redis_key(notification_id=cleaned_id, namespace=resolved_ns)
    committed_revision: int | None = None

    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable for delete"
        ) from error

    try:
        for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
            read_replies = await session.execute_pipeline(
                commands=(
                    ("WATCH", item_key),
                    ("GET", item_key),
                )
            )
            raw_value = read_replies[1] if len(read_replies) >= 2 else None
            existing = (
                decode_notification_item(raw_json=raw_value) if isinstance(raw_value, str) else None
            )
            tx_commands: list[tuple[str, ...]] = [
                ("MULTI",),
                (
                    "SET",
                    tombstone_redis_key(key_suffix=cleaned_id, namespace=resolved_ns),
                    "1",
                    "EX",
                    ttl_sec,
                ),
            ]
            if existing is not None and existing.dedupe_key:
                tx_commands.append(
                    (
                        "SET",
                        tombstone_redis_key(key_suffix=existing.dedupe_key, namespace=resolved_ns),
                        "1",
                        "EX",
                        ttl_sec,
                    )
                )
            tx_commands.extend(
                (
                    ("DEL", item_key),
                    ("ZREM", resolved_ns.index_key, cleaned_id),
                    ("INCR", resolved_ns.revision_key),
                    ("PERSIST", resolved_ns.revision_key),
                    ("EXEC",),
                )
            )
            tx_replies = await session.execute_pipeline(commands=tuple(tx_commands))
            exec_reply = tx_replies[-1] if tx_replies else None
            if exec_reply is None:
                continue
            if not isinstance(exec_reply, list) or not exec_reply:
                raise notification_store_unavailable_error(
                    detail="Notification delete transaction returned an invalid commit"
                )
            committed_revision = parse_optional_non_negative_int(value=exec_reply[-2])
            if committed_revision is None:
                raise notification_store_unavailable_error(
                    detail="Notification delete transaction returned no commit revision"
                )
            break
        else:
            raise notification_store_unavailable_error(
                detail="Notification delete conflicted past retry budget"
            )
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification delete failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification delete commit revision was not retained"
        )
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.DELETED,
        revision=committed_revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=None,
        items=None,
        deletedId=cleaned_id,
    )
    await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=resolved_ns.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
    )


async def clear_all_notifications_with_tombstones(
    *,
    endpoint: RedisEndpoint,
    now_ms: int,
    timeout_seconds: float,
    namespace: NotificationRecipientNamespace | None = None,
) -> None:
    """Atomically clear all notifications, persist 3-day tombstones + clear watermark, and publish.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace; defaults to unscoped local namespace.
    Return:
        None.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    index_key = resolved_ns.index_key
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))
    committed_revision: int | None = None

    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail="Notification Redis store is unavailable for clear-all"
        ) from error

    try:
        for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
            read_replies = await session.execute_pipeline(
                commands=(
                    ("WATCH", index_key, resolved_ns.cleared_at_key),
                    ("ZREVRANGE", index_key, "0", "-1"),
                    ("GET", resolved_ns.cleared_at_key),
                )
            )
            empty_replies: list[RespValue] = []
            raw_ids: list[RespValue] = (
                read_replies[1]
                if len(read_replies) >= 2 and isinstance(read_replies[1], list)
                else empty_replies
            )
            raw_prev_cleared = read_replies[2] if len(read_replies) >= 3 else None
            prev_cleared = parse_optional_non_negative_int(value=raw_prev_cleared)
            effective_cleared_at = max(now_ms, prev_cleared) if prev_cleared is not None else now_ms

            existing_ids = [entry for entry in raw_ids if isinstance(entry, str) and entry]
            item_keys = [
                item_redis_key(notification_id=entry, namespace=resolved_ns)
                for entry in existing_ids
            ]

            tombstone_commands: list[tuple[str, ...]] = [
                ("MULTI",),
                ("SET", resolved_ns.cleared_at_key, str(effective_cleared_at), "EX", ttl_sec),
            ]
            tombstone_commands.extend(
                (
                    "SET",
                    tombstone_redis_key(key_suffix=entry, namespace=resolved_ns),
                    "1",
                    "EX",
                    ttl_sec,
                )
                for entry in existing_ids
            )
            if item_keys:
                fetched = await session.execute_pipeline(commands=(("MGET", *item_keys),))
                raw_items = fetched[0] if fetched and isinstance(fetched[0], list) else []
                for raw_entry in raw_items:
                    if not isinstance(raw_entry, str):
                        continue
                    decoded = decode_notification_item(raw_json=raw_entry)
                    if decoded is not None and decoded.dedupe_key:
                        tombstone_commands.append(
                            (
                                "SET",
                                tombstone_redis_key(
                                    key_suffix=decoded.dedupe_key,
                                    namespace=resolved_ns,
                                ),
                                "1",
                                "EX",
                                ttl_sec,
                            )
                        )

            keys_to_delete = [index_key, *item_keys]
            tombstone_commands.extend(
                (
                    ("DEL", *keys_to_delete),
                    ("INCR", resolved_ns.revision_key),
                    ("PERSIST", resolved_ns.revision_key),
                    ("EXEC",),
                )
            )
            tx_replies = await session.execute_pipeline(commands=tuple(tombstone_commands))
            exec_reply = tx_replies[-1] if tx_replies else None
            if exec_reply is None:
                continue
            if not isinstance(exec_reply, list) or not exec_reply:
                raise notification_store_unavailable_error(
                    detail="Notification clear-all transaction returned an invalid commit"
                )
            committed_revision = parse_optional_non_negative_int(value=exec_reply[-2])
            if committed_revision is None:
                raise notification_store_unavailable_error(
                    detail="Notification clear-all transaction returned no commit revision"
                )
            break
        else:
            raise notification_store_unavailable_error(
                detail="Notification clear-all conflicted past retry budget"
            )
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail="Notification clear-all failed before durable commit"
        ) from error
    finally:
        await session.aclose()

    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification clear-all commit revision was not retained"
        )
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.CLEARED,
        revision=committed_revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=None,
        items=None,
        deletedId=None,
    )
    await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=resolved_ns.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
    )
