"""Atomic notification mark-read, delete, and clear-all tombstone mutations."""

from app.console.schema.notifications.console_notification_schema import ConsoleNotificationItem
from app.console.utils.notification_cas_utils import (
    extract_cas_exec_revision,
    open_notification_cas_session,
    publish_notification_event,
    run_notification_cas_retries,
    update_item_on_session,
)
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    copy_notification_with_state,
    decode_notification_item,
    item_redis_key,
    notification_store_unavailable_error,
    parse_optional_non_negative_int,
    tombstone_redis_key,
)
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
)
from app.shared.redis.redis_pool import PooledRedisSession, RedisConnectionPool
from app.shared.redis.resp_wire import RespValue


def _mark_read(item: ConsoleNotificationItem) -> ConsoleNotificationItem | None:
    """Return the read copy, or None when the item is already read."""
    if item.read:
        return None
    return copy_notification_with_state(item=item, read=True, archived=item.archived)


async def mark_single_item_read_atomically(
    *,
    notification_id: str,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
) -> bool:
    """Atomically mark one stored notification read without resurrecting a deleted item.

    Args:
        notification_id: Notification ID to mark read.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        True when an unread item was updated; False when absent, tombstoned, or already read.
    """

    async def _attempt(
        session: PooledRedisSession,
    ) -> tuple[bool, tuple[ConsoleNotificationItem | None, int | None] | None]:
        return await update_item_on_session(
            session=session,
            item_id=notification_id,
            apply=_mark_read,
            now_ms=now_ms,
            namespace=namespace,
            operation_label="mark-read",
        )

    outcome = await run_notification_cas_retries(
        redis_pool=redis_pool,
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
        namespace=namespace,
        event_kind=ConsoleNotificationEventKindEnum.UPDATED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        item=updated_item,
        deleted_id=None,
    )
    return True


async def mark_all_unread_atomically(
    *,
    active_ids: list[str],
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
) -> int:
    """Atomically mark every active unread item read without resurrecting concurrent deletes.

    Args:
        active_ids: Ordered notification IDs currently present in the recipient index.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    Return:
        Count of items left unread because every CAS attempt conflicted.
    """
    committed_revision: int | None = None
    still_unread = 0
    async with open_notification_cas_session(
        redis_pool=redis_pool,
        timeout_seconds=timeout_seconds,
        operation_label="mark-all-read",
    ) as session:
        for item_id in active_ids:
            for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
                done, outcome = await update_item_on_session(
                    session=session,
                    item_id=item_id,
                    apply=_mark_read,
                    now_ms=now_ms,
                    namespace=namespace,
                    operation_label="mark-all-read",
                )
                if done:
                    if outcome[1] is not None:
                        committed_revision = outcome[1]
                    break
            else:
                still_unread += 1
    if committed_revision is not None:
        await publish_notification_event(
            namespace=namespace,
            event_kind=ConsoleNotificationEventKindEnum.READ_ALL,
            revision=committed_revision,
            now_ms=now_ms,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
            item=None,
            deleted_id=None,
        )
    return still_unread


async def delete_notification_with_tombstone(
    *,
    cleaned_id: str,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
) -> None:
    """Atomically delete one notification, persist 3-day tombstones, and broadcast DELETED.

    Args:
        cleaned_id: Stripped notification identifier.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    """
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))
    item_key = item_redis_key(notification_id=cleaned_id, namespace=namespace)

    async def _attempt(session: PooledRedisSession) -> tuple[bool, int | None]:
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
                tombstone_redis_key(key_suffix=cleaned_id, namespace=namespace),
                "1",
                "EX",
                ttl_sec,
            ),
        ]
        if existing is not None and existing.dedupe_key:
            tx_commands.append(
                (
                    "SET",
                    tombstone_redis_key(key_suffix=existing.dedupe_key, namespace=namespace),
                    "1",
                    "EX",
                    ttl_sec,
                )
            )
        tx_commands.extend(
            (
                ("DEL", item_key),
                ("ZREM", namespace.index_key, cleaned_id),
                ("INCR", namespace.revision_key),
                ("PERSIST", namespace.revision_key),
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
        redis_pool=redis_pool,
        timeout_seconds=timeout_seconds,
        operation_label="delete",
        attempt_fn=_attempt,
    )
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification delete commit revision was not retained"
        )
    await publish_notification_event(
        namespace=namespace,
        event_kind=ConsoleNotificationEventKindEnum.DELETED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        deleted_id=cleaned_id,
        item=None,
    )


async def clear_all_notifications_with_tombstones(
    *,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace,
) -> None:
    """Atomically clear all notifications, persist 3-day tombstones + clear watermark, and publish.

    Args:
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for Pub/Sub broadcast.
        namespace: Recipient namespace isolating keys and Pub/Sub channel.
    """
    index_key = namespace.index_key
    ttl_sec = str(int(ConsoleNotificationBudgetEnum.RETENTION_SECONDS))

    async def _attempt(session: PooledRedisSession) -> tuple[bool, int | None]:
        read_replies = await session.execute_pipeline(
            commands=(
                ("WATCH", index_key, namespace.cleared_at_key),
                ("ZREVRANGE", index_key, "0", "-1"),
                ("GET", namespace.cleared_at_key),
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
            item_redis_key(notification_id=entry, namespace=namespace) for entry in existing_ids
        ]
        tombstone_commands: list[tuple[str, ...]] = [
            ("MULTI",),
            ("SET", namespace.cleared_at_key, str(effective_cleared_at), "EX", ttl_sec),
        ]
        tombstone_commands.extend(
            (
                "SET",
                tombstone_redis_key(key_suffix=entry, namespace=namespace),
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
                            tombstone_redis_key(key_suffix=decoded.dedupe_key, namespace=namespace),
                            "1",
                            "EX",
                            ttl_sec,
                        )
                    )
        tombstone_commands.extend(
            (
                ("DEL", index_key, *item_keys),
                ("INCR", namespace.revision_key),
                ("PERSIST", namespace.revision_key),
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
        redis_pool=redis_pool,
        timeout_seconds=timeout_seconds,
        operation_label="clear-all",
        attempt_fn=_attempt,
    )
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail="Notification clear-all commit revision was not retained"
        )
    await publish_notification_event(
        namespace=namespace,
        event_kind=ConsoleNotificationEventKindEnum.CLEARED,
        revision=committed_revision,
        now_ms=now_ms,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
        item=None,
        deleted_id=None,
    )
