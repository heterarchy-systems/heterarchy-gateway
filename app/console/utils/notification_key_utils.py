"""Recipient namespace, Redis key builders, TTL math, and notification JSON decoding."""

import hashlib
import json
import os
from dataclasses import dataclass

from fastapi import status

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
)
from app.console.schema.notifications.console_notification_target_normalizer import (
    normalize_legacy_notification_json_object,
)
from app.console.utils.json_field_utils import as_json_object
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationRedisEnum,
    ConsoleNotificationTargetModeEnum,
    ConsoleNotificationToneEnum,
)
from app.shared.redis.resp_wire import RespValue


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationRecipientNamespace:
    """Isolated Redis keyspace and Pub/Sub channel bound to one recipient scope."""

    recipient_id: str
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

    Return:
        Stable ``osuid-{uid}`` namespace independent of API credential rotation.
    """
    recipient_id = f"osuid-{os.getuid()}"
    return recipient_id


def build_recipient_namespace(
    *,
    recipient_id: str,
) -> NotificationRecipientNamespace:
    """Construct canonical Redis key prefixes and channel name for one recipient scope.

    Args:
        recipient_id: Opaque recipient identifier.
    Return:
        Immutable NotificationRecipientNamespace isolating keys and Pub/Sub channel.
    """
    base_prefix = f"{ConsoleNotificationRedisEnum.RECIPIENT_PREFIX.value}{recipient_id}:"
    scoped_ns = NotificationRecipientNamespace(
        recipient_id=recipient_id,
        index_key=f"{base_prefix}index",
        item_key_prefix=f"{base_prefix}item:",
        tombstone_key_prefix=f"{base_prefix}tombstone:",
        cleared_at_key=f"{base_prefix}cleared_at",
        revision_key=f"{base_prefix}rev",
        pubsub_channel=f"{ConsoleNotificationRedisEnum.PUBSUB_CHANNEL.value}:{recipient_id}",
    )
    return scoped_ns


def deterministic_notification_id(
    *,
    dedupe_key: str,
    recipient_id: str,
) -> str:
    """Derive a stable notification identifier for one recipient scope and deduplication key.

    Args:
        dedupe_key: Normalized deduplication key.
        recipient_id: Opaque recipient identifier isolating shared-service IDs.
    Return:
        Canonical ``notif-{sha256[:16]}`` identifier.
    """
    material = f"{recipient_id}:{dedupe_key}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    notif_id = f"notif-{digest}"
    return notif_id


def tombstone_redis_key(
    *,
    key_suffix: str,
    namespace: NotificationRecipientNamespace,
) -> str:
    """Format the Redis 3-day tombstone key protecting deleted/cleared notifications.

    Args:
        key_suffix: Notification ID or deduplication key.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        Full Redis tombstone key.
    """
    full_key = f"{namespace.tombstone_key_prefix}{key_suffix}"
    return full_key


def item_redis_key(
    *,
    notification_id: str,
    namespace: NotificationRecipientNamespace,
) -> str:
    """Format the canonical Redis item key for one stored notification.

    Args:
        notification_id: Notification identifier.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        Full Redis item key.
    """
    full_key = f"{namespace.item_key_prefix}{notification_id}"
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


def copy_notification_with_state(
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
