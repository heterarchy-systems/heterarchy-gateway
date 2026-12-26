"""Shared Redis WATCH/MULTI/EXEC session runner, state loaders, and Pub/Sub broadcast."""

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationPubSubEvent,
)
from app.console.utils.notification_key_utils import (
    NotificationItemStoreState,
    NotificationRecipientNamespace,
    decode_notification_item,
    item_redis_key,
    notification_store_unavailable_error,
    parse_optional_non_negative_int,
    tombstone_redis_key,
)
from app.console.utils.redis_resp_client import (
    RedisEndpoint,
    RedisRespError,
    RedisSession,
    RespValue,
    execute_redis_pipeline,
    open_redis_session,
)
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def open_notification_cas_session(
    *,
    endpoint: RedisEndpoint,
    timeout_seconds: float,
    operation_label: str,
) -> AsyncGenerator[RedisSession]:
    """Open one Redis session for CAS mutations with uniform 503 error mapping and cleanup.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        timeout_seconds: Redis socket command timeout.
        operation_label: Human-readable label for failure diagnostics.
    Yields:
        Open RedisSession closed deterministically on exit.
    """
    try:
        session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    except (OSError, TimeoutError, RedisRespError, ValueError) as error:
        raise notification_store_unavailable_error(
            detail=f"Notification Redis store is unavailable for {operation_label}"
        ) from error
    try:
        yield session
    except BaseExcept:
        raise
    except (OSError, TimeoutError, RedisRespError, ValueError, Exception) as error:
        raise notification_store_unavailable_error(
            detail=f"Notification {operation_label} failed before durable commit"
        ) from error
    finally:
        await session.aclose()


def extract_cas_exec_revision(
    *,
    exec_reply: RespValue,
    min_length: int,
    revision_index: int,
    operation_label: str,
) -> int:
    """Validate an EXEC reply array and extract its committed integer revision.

    Args:
        exec_reply: Final element returned by a MULTI/EXEC pipeline.
        min_length: Minimum reply array length required for validity.
        revision_index: Position inside ``exec_reply`` holding the INCR revision.
        operation_label: Human-readable label for failure diagnostics.
    Return:
        Non-negative committed revision integer.
    """
    if not isinstance(exec_reply, list) or len(exec_reply) < min_length:
        raise notification_store_unavailable_error(
            detail=f"Notification {operation_label} transaction returned an invalid commit"
        )
    committed_revision = parse_optional_non_negative_int(value=exec_reply[revision_index])
    if committed_revision is None:
        raise notification_store_unavailable_error(
            detail=f"Notification {operation_label} transaction returned no commit revision"
        )
    return committed_revision


async def run_notification_cas_retries[ResultT](
    *,
    endpoint: RedisEndpoint,
    timeout_seconds: float,
    operation_label: str,
    attempt_fn: Callable[[RedisSession], Awaitable[tuple[bool, ResultT | None]]],
) -> ResultT | None:
    """Execute one WATCH/MULTI/EXEC callback across ``CAS_MAX_RETRIES`` attempts.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        timeout_seconds: Redis socket command timeout.
        operation_label: Human-readable label for conflict and error diagnostics.
        attempt_fn: Callback returning ``(done, result)``; ``(False, None)`` retries after conflict.
    Return:
        Callback result when ``done`` is True.
    """
    async with open_notification_cas_session(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
        operation_label=operation_label,
    ) as session:
        for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
            done, result = await attempt_fn(session)
            if done:
                return result
    raise notification_store_unavailable_error(
        detail=f"Notification {operation_label} conflicted past retry budget"
    )


async def publish_notification_event(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    event_kind: ConsoleNotificationEventKindEnum,
    revision: int,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    item: ConsoleNotificationItem | None = None,
    deleted_id: str | None = None,
) -> bool:
    """Construct and best-effort publish a ConsoleNotificationPubSubEvent.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        event_kind: Notification lifecycle event kind.
        revision: Durable committed revision integer.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Bounded Redis command timeout.
        redis_pool: Shared RedisConnectionPool for bounded PUBLISH execution.
        item: Optional affected ConsoleNotificationItem.
        deleted_id: Optional deleted notification identifier.
    Return:
        True when Redis PUBLISH succeeded; False otherwise.
    """
    event = ConsoleNotificationPubSubEvent(
        kind=event_kind,
        revision=revision,
        timestampMs=now_ms,
        redisConnected=True,
        item=item,
        items=None,
        deletedId=deleted_id,
    )
    return await publish_pubsub_event_best_effort(
        endpoint=endpoint,
        channel=namespace.pubsub_channel,
        event=event,
        timeout_seconds=timeout_seconds,
        redis_pool=redis_pool,
    )


async def read_notification_revision(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
) -> int:
    """Read the monotonic durable mutation revision for one recipient namespace.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for socket reuse.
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
    redis_pool: RedisConnectionPool,
) -> NotificationItemStoreState:
    """Read tombstone, clear-all watermark, and item durability state in one Redis round-trip.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        notif_id: Notification identifier.
        dedupe_key: Optional deduplication key.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for socket reuse.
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
    redis_pool: RedisConnectionPool,
) -> bool:
    """Publish a notification Pub/Sub event after durable Redis commit with 1 bounded retry.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        channel: Target recipient Pub/Sub channel.
        event: Typed notification lifecycle event envelope.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for bounded PUBLISH execution.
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
                redis_pool=redis_pool,
            )
            return True
        except OSError, TimeoutError, RedisRespError, ValueError:
            _LOGGER.debug(
                "Retrying Redis notification PUBLISH on %s after transient error", channel
            )
            continue
    _LOGGER.warning(
        "Redis durable notification commit succeeded but Pub/Sub PUBLISH failed on %s",
        channel,
    )
    return False
