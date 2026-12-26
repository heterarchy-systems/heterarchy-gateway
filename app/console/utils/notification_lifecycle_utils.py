"""Atomic notification mark-read, delete, and clear-all tombstone mutations."""

from app.console.schema.notifications.console_notification_schema import ConsoleNotificationItem
from app.console.utils.notification_cas_utils import (
    extract_cas_exec_revision,
    open_notification_cas_session,
    publish_notification_event,
    run_notification_cas_retries,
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
from app.console.utils.redis_resp_client import RedisEndpoint, RedisSession, RespValue
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTargetModeEnum,
    ConsoleNotificationToneEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool


def _copy_notification_as_read(*, item: ConsoleNotificationItem) -> ConsoleNotificationItem:
    """Reconstruct a strict ConsoleNotificationItem with ``read=True``."""
    return ConsoleNotificationItem(
        id=item.id,
        title=item.title,
        body=item.body,
        category=ConsoleNotificationCategoryEnum(item.category),
        tone=ConsoleNotificationToneEnum(item.tone),
        createdAtMs=item.created_at_ms,
        read=True,
        archived=item.archived,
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


async def _mark_item_read_on_session(
    *,
    session: RedisSession,
    item_id: str,
    now_ms: int,
    namespace: NotificationRecipientNamespace,
    operation_label: str,
) -> tuple[bool, tuple[ConsoleNotificationItem | None, int | None]]:
    """Run one WATCH/MULTI/EXEC mark-read attempt for ``item_id`` on an open session."""
    item_key = item_redis_key(notification_id=item_id, namespace=namespace)
    tomb_key = tombstone_redis_key(key_suffix=item_id, namespace=namespace)
    read_replies = await session.execute_pipeline(
        commands=(
            ("WATCH", item_key, tomb_key),
            ("MGET", item_key, tomb_key),
        )
    )
    mget_frame = read_replies[1] if len(read_replies) >= 2 else None
    if not isinstance(mget_frame, list) or len(mget_frame) < 2:
        await session.execute_command(parts=("UNWATCH",))
        return (True, (None, None))
    raw_item, tomb_val = mget_frame[0], mget_frame[1]
    decoded = decode_notification_item(raw_json=raw_item) if isinstance(raw_item, str) else None
    if tomb_val is not None or decoded is None or decoded.read:
        await session.execute_command(parts=("UNWATCH",))
        return (True, (None, None))
    candidate = _copy_notification_as_read(item=decoded)
    ttl_ms = str(remaining_notification_ttl_ms(created_at_ms=decoded.created_at_ms, now_ms=now_ms))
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
        return (False, (None, None))
    committed_revision = extract_cas_exec_revision(
        exec_reply=exec_reply,
        min_length=2,
        revision_index=1,
        operation_label=operation_label,
    )
    return (True, (candidate, committed_revision))


async def mark_single_item_read_atomically(
    *,
    endpoint: RedisEndpoint,
    notification_id: str,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
) -> bool:
    """Atomically mark one stored notification read without resurrecting a deleted item.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        notification_id: Notification ID to mark read.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Optional recipient namespace; defaults to local namespace.
    Return:
        True when an unread item was updated; False when absent, tombstoned, or already read.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()

    async def _attempt(
        session: RedisSession,
    ) -> tuple[bool, tuple[ConsoleNotificationItem | None, int | None] | None]:
        return await _mark_item_read_on_session(
            session=session,
            item_id=notification_id,
            now_ms=now_ms,
            namespace=resolved_ns,
            operation_label="mark-read",
        )

    outcome = await run_notification_cas_retries(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
        operation_label="mark-read",
        attempt_fn=_attempt,
    )
    if outcome is None or outcome[0] is None:
        return False
    updated_item, committed_revision = outcome
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification mark-read commit revision was not retained"
        )
    await publish_notification_event(
        endpoint=endpoint,
        namespace=resolved_ns,
        event_kind=ConsoleNotificationEventKindEnum.UPDATED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        item=updated_item,
    )
    return True


async def mark_all_unread_atomically(
    *,
    endpoint: RedisEndpoint,
    active_ids: list[str],
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
) -> int:
    """Atomically mark every active unread item read without resurrecting concurrent deletes.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        active_ids: Ordered notification IDs currently present in the recipient index.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Optional recipient namespace; defaults to local namespace.
    Return:
        Remaining unread notification count (0 when completed).
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    committed_revision: int | None = None
    async with open_notification_cas_session(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
        operation_label="mark-all-read",
    ) as session:
        for item_id in active_ids:
            for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
                done, outcome = await _mark_item_read_on_session(
                    session=session,
                    item_id=item_id,
                    now_ms=now_ms,
                    namespace=resolved_ns,
                    operation_label="mark-all-read",
                )
                if done:
                    if outcome[1] is not None:
                        committed_revision = outcome[1]
                    break
    if committed_revision is not None:
        await publish_notification_event(
            endpoint=endpoint,
            namespace=resolved_ns,
            event_kind=ConsoleNotificationEventKindEnum.READ_ALL,
            revision=committed_revision,
            now_ms=now_ms,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
        )
    return 0


async def delete_notification_with_tombstone(
    *,
    endpoint: RedisEndpoint,
    cleaned_id: str,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
) -> None:
    """Atomically delete one notification, persist 3-day tombstones, and broadcast DELETED.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        cleaned_id: Stripped notification identifier.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Optional recipient namespace; defaults to local namespace.
    Return:
        None.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))
    item_key = item_redis_key(notification_id=cleaned_id, namespace=resolved_ns)

    async def _attempt(session: RedisSession) -> tuple[bool, int | None]:
        read_replies = await session.execute_pipeline(
            commands=(("WATCH", item_key), ("GET", item_key))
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
            return (False, None)
        revision = extract_cas_exec_revision(
            exec_reply=exec_reply,
            min_length=1,
            revision_index=-2,
            operation_label="delete",
        )
        return (True, revision)

    committed_revision = await run_notification_cas_retries(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
        operation_label="delete",
        attempt_fn=_attempt,
    )
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification delete commit revision was not retained"
        )
    await publish_notification_event(
        endpoint=endpoint,
        namespace=resolved_ns,
        event_kind=ConsoleNotificationEventKindEnum.DELETED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        deleted_id=cleaned_id,
    )


async def clear_all_notifications_with_tombstones(
    *,
    endpoint: RedisEndpoint,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
) -> None:
    """Atomically clear all notifications, persist 3-day tombstones + clear watermark, and publish.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Optional recipient namespace; defaults to local namespace.
    Return:
        None.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    index_key = resolved_ns.index_key
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))

    async def _attempt(session: RedisSession) -> tuple[bool, int | None]:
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
            item_redis_key(notification_id=entry, namespace=resolved_ns) for entry in existing_ids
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
                                key_suffix=decoded.dedupe_key, namespace=resolved_ns
                            ),
                            "1",
                            "EX",
                            ttl_sec,
                        )
                    )
        tombstone_commands.extend(
            (
                ("DEL", index_key, *item_keys),
                ("INCR", resolved_ns.revision_key),
                ("PERSIST", resolved_ns.revision_key),
                ("EXEC",),
            )
        )
        tx_replies = await session.execute_pipeline(commands=tuple(tombstone_commands))
        exec_reply = tx_replies[-1] if tx_replies else None
        if exec_reply is None:
            return (False, None)
        revision = extract_cas_exec_revision(
            exec_reply=exec_reply,
            min_length=1,
            revision_index=-2,
            operation_label="clear-all",
        )
        return (True, revision)

    committed_revision = await run_notification_cas_retries(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
        operation_label="clear-all",
        attempt_fn=_attempt,
    )
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification clear-all commit revision was not retained"
        )
    await publish_notification_event(
        endpoint=endpoint,
        namespace=resolved_ns,
        event_kind=ConsoleNotificationEventKindEnum.CLEARED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
    )
