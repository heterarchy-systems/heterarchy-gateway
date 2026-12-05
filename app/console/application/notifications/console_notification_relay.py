"""SSE relay forwarding live Redis Pub/Sub notification events with snapshot overlap convergence."""

import asyncio
import logging
from collections.abc import AsyncIterator

from app.console.application.notifications.console_notification_app import (
    ConsoleNotificationApplication,
)
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationPubSubEvent,
)
from app.console.utils.notification_recovery_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
    load_item_store_state,
    read_notification_revision,
)
from app.console.utils.redis_resp_client import (
    WRITER_CLOSE_TIMEOUT_SECONDS,
    RedisEndpoint,
    close_stream_writer,
    iter_pubsub_messages,
    open_pubsub_subscription,
    parse_redis_endpoint,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.sse.sse_streaming import (
    SSE_KEEPALIVE_BYTES,
    DeadlineStreamingResponse,
    encode_sse_frame,
)

_LOGGER = logging.getLogger(__name__)


def _should_skip_snapshot_duplicate(
    *,
    parsed: ConsoleNotificationPubSubEvent,
    snapshot_keys: set[tuple[str, int]],
) -> bool:
    """Return True when a Pub/Sub CREATED frame repeats an item already sent in SNAPSHOT.

    Args:
        parsed: Validated Pub/Sub notification event.
        snapshot_keys: Set of ``(item.id, item.created_at_ms)`` pairs sent in initial SNAPSHOT.
    Return:
        True when duplicate CREATED event should be skipped; False otherwise.
    """
    if parsed.kind == ConsoleNotificationEventKindEnum.CREATED and parsed.item is not None:
        return (parsed.item.id, parsed.item.created_at_ms) in snapshot_keys
    return False


async def _should_suppress_stale_overlap_create(
    *,
    parsed: ConsoleNotificationPubSubEvent,
    snapshot_taken_ms: int,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool | None = None,
) -> bool:
    """Suppress a CREATED frame from the subscribe-to-snapshot overlap window if already deleted.

    Args:
        parsed: Validated Pub/Sub notification event.
        snapshot_taken_ms: Epoch millisecond timestamp captured right after SNAPSHOT load.
        endpoint: Parsed Redis TCP endpoint.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Optional shared RedisConnectionPool for socket reuse.
    Return:
        True when the overlapped CREATED item was deleted or cleared before SNAPSHOT; False else.
    """
    if (
        parsed.kind != ConsoleNotificationEventKindEnum.CREATED
        or parsed.item is None
        or parsed.timestamp_ms > snapshot_taken_ms
    ):
        return False
    try:
        state = await load_item_store_state(
            endpoint=endpoint,
            notif_id=parsed.item.id,
            dedupe_key=parsed.item.dedupe_key,
            namespace=namespace,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
        )
    except OSError, TimeoutError, ValueError, Exception:
        return False
    if state.tombstoned or state.item is None:
        return True
    if state.cleared_at_ms is not None and parsed.item.created_at_ms <= state.cleared_at_ms:
        return True
    return False


def _apply_live_event_to_snapshot_keys(
    *,
    parsed: ConsoleNotificationPubSubEvent,
    snapshot_keys: set[tuple[str, int]],
) -> None:
    """Track live creations and deletions in the active snapshot key set for ongoing dedupe.

    Args:
        parsed: Forwarded live notification event.
        snapshot_keys: Mutable set of ``(item.id, item.created_at_ms)`` tuples seen by client.
    Return:
        None.
    """
    if parsed.kind == ConsoleNotificationEventKindEnum.CREATED and parsed.item is not None:
        snapshot_keys.add((parsed.item.id, parsed.item.created_at_ms))
    elif parsed.kind == ConsoleNotificationEventKindEnum.DELETED and parsed.deleted_id is not None:
        to_remove = [pair for pair in snapshot_keys if pair[0] == parsed.deleted_id]
        for pair in to_remove:
            snapshot_keys.discard(pair)
    elif parsed.kind == ConsoleNotificationEventKindEnum.CLEARED:
        snapshot_keys.clear()


def _build_snapshot_sse_frame(
    *,
    items: list[ConsoleNotificationItem],
    revision: int,
    redis_connected: bool,
    max_bytes: int,
) -> bytes:
    """Serialize a SNAPSHOT notification SSE frame.

    Args:
        items: Active newest-first notification list.
        redis_connected: Whether Redis is currently healthy.
        max_bytes: Configured SSE frame byte limit.
    Return:
        Encoded UTF-8 SSE frame bytes.
    """
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.SNAPSHOT,
        revision=revision,
        timestampMs=now_epoch_ms(),
        redisConnected=redis_connected,
        item=None,
        items=items,
        deletedId=None,
    )
    frame = encode_sse_frame(
        event="notification",
        data=event.model_dump_json(by_alias=True),
        max_frame_bytes=max_bytes,
    )
    return frame


async def _iter_notification_pubsub_sse(
    *,
    redis_url: str,
    orchestration_calling: OrchestrationCalling | None = None,
    recipient_id: str | None = None,
    poll_timeout_seconds: float | None = None,
    redis_pool: RedisConnectionPool | None = None,
) -> AsyncIterator[bytes]:
    """Subscribe to Redis Pub/Sub BEFORE taking the 3-day snapshot, then stream converged frames.

    Args:
        redis_url: Configured redis:// endpoint URL.
        orchestration_calling: Optional Orchestration client for missed-completion recovery.
        recipient_id: Optional opaque recipient scope isolating Redis keys and Pub/Sub channel.
        poll_timeout_seconds: Optional keepalive/resync poll interval override for tests.
        redis_pool: Optional shared RedisConnectionPool reused for revision keepalive polls.
    Return:
        Async iterator of encoded UTF-8 SSE frames and keepalive comments.
    """
    endpoint = parse_redis_endpoint(redis_url=redis_url)
    namespace = build_recipient_namespace(recipient_id=recipient_id)
    channel = namespace.pubsub_channel
    connect_timeout = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0
    keepalive_sec = (
        poll_timeout_seconds
        if poll_timeout_seconds is not None and poll_timeout_seconds > 0.0
        else float(ConsoleNotificationBudgetEnum.SSE_KEEPALIVE_SECONDS)
    )
    max_bytes = int(ConsoleNotificationBudgetEnum.SSE_MAX_FRAME_BYTES)

    owned_pool: RedisConnectionPool | None = None
    active_pool = redis_pool
    if active_pool is None:
        owned_pool = RedisConnectionPool(
            redis_url=redis_url,
            max_size=2,
            connect_timeout_seconds=connect_timeout,
            command_timeout_seconds=connect_timeout,
        )
        active_pool = owned_pool

    reader: asyncio.StreamReader | None = None
    writer: asyncio.StreamWriter | None = None
    try:
        try:
            reader, writer = await open_pubsub_subscription(
                endpoint=endpoint,
                channel=channel,
                connect_timeout_seconds=connect_timeout,
            )
        except Exception:
            reader = None
            writer = None

        initial_app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=orchestration_calling,
            recipient_id=recipient_id,
        )
        snapshot_res, last_seen_rev = await initial_app.list_notifications_with_revision()

        snapshot_taken_ms = now_epoch_ms()
        yield _build_snapshot_sse_frame(
            items=snapshot_res.items,
            revision=last_seen_rev,
            redis_connected=snapshot_res.redis_connected,
            max_bytes=max_bytes,
        )
        if reader is None or writer is None or not snapshot_res.redis_connected:
            return

        pooled_app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=orchestration_calling,
            recipient_id=recipient_id,
            redis_pool=active_pool,
        )
        snapshot_keys = {(item.id, item.created_at_ms) for item in snapshot_res.items}
        try:
            async for raw_payload in iter_pubsub_messages(
                reader=reader,
                writer=writer,
                channel=channel,
                poll_timeout_seconds=keepalive_sec,
                close_on_exit=False,
            ):
                if raw_payload is None:
                    remote_rev = await read_notification_revision(
                        endpoint=endpoint,
                        namespace=namespace,
                        timeout_seconds=connect_timeout,
                        redis_pool=active_pool,
                    )
                    if remote_rev != last_seen_rev:
                        (
                            resync_res,
                            last_seen_rev,
                        ) = await pooled_app.list_notifications_with_revision()
                        snapshot_taken_ms = now_epoch_ms()
                        snapshot_keys = {(item.id, item.created_at_ms) for item in resync_res.items}
                        yield _build_snapshot_sse_frame(
                            items=resync_res.items,
                            revision=last_seen_rev,
                            redis_connected=resync_res.redis_connected,
                            max_bytes=max_bytes,
                        )
                        continue
                    yield SSE_KEEPALIVE_BYTES
                    continue

                try:
                    parsed = ConsoleNotificationPubSubEvent.model_validate_json(raw_payload)
                except ValueError:
                    resync_res, last_seen_rev = await pooled_app.list_notifications_with_revision()
                    snapshot_taken_ms = now_epoch_ms()
                    snapshot_keys = {(item.id, item.created_at_ms) for item in resync_res.items}
                    yield _build_snapshot_sse_frame(
                        items=resync_res.items,
                        revision=last_seen_rev,
                        redis_connected=resync_res.redis_connected,
                        max_bytes=max_bytes,
                    )
                    continue

                if parsed.revision <= last_seen_rev:
                    continue
                if parsed.revision > last_seen_rev + 1:
                    resync_res, last_seen_rev = await pooled_app.list_notifications_with_revision()
                    snapshot_taken_ms = now_epoch_ms()
                    snapshot_keys = {(item.id, item.created_at_ms) for item in resync_res.items}
                    yield _build_snapshot_sse_frame(
                        items=resync_res.items,
                        revision=last_seen_rev,
                        redis_connected=resync_res.redis_connected,
                        max_bytes=max_bytes,
                    )
                    continue

                if _should_skip_snapshot_duplicate(parsed=parsed, snapshot_keys=snapshot_keys):
                    continue
                if await _should_suppress_stale_overlap_create(
                    parsed=parsed,
                    snapshot_taken_ms=snapshot_taken_ms,
                    endpoint=endpoint,
                    namespace=namespace,
                    timeout_seconds=connect_timeout,
                    redis_pool=active_pool,
                ):
                    continue

                _apply_live_event_to_snapshot_keys(parsed=parsed, snapshot_keys=snapshot_keys)
                last_seen_rev = parsed.revision
                yield encode_sse_frame(
                    event="notification",
                    data=raw_payload,
                    max_frame_bytes=max_bytes,
                )
        except Exception:
            return
    finally:
        try:
            await close_stream_writer(
                writer=writer,
                timeout_seconds=min(connect_timeout, WRITER_CLOSE_TIMEOUT_SECONDS),
            )
        finally:
            if owned_pool is not None:
                await owned_pool.aclose()


def open_notification_pubsub_response(
    *,
    redis_url: str,
    orchestration_calling: OrchestrationCalling | None = None,
    recipient_id: str | None = None,
    redis_pool: RedisConnectionPool | None = None,
) -> DeadlineStreamingResponse:
    """Create a bounded text/event-stream response subscribed to Redis Pub/Sub.

    Args:
        redis_url: Configured redis:// endpoint URL.
        orchestration_calling: Optional Orchestration client for missed-completion recovery.
        recipient_id: Optional opaque recipient scope isolating Redis keys and Pub/Sub channel.
        redis_pool: Optional shared RedisConnectionPool reused for revision keepalive polls.
    Return:
        DeadlineStreamingResponse streaming live notification events.
    """
    send_timeout = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0
    result = DeadlineStreamingResponse(
        body=_iter_notification_pubsub_sse(
            redis_url=redis_url,
            orchestration_calling=orchestration_calling,
            recipient_id=recipient_id,
            redis_pool=redis_pool,
        ),
        send_timeout_seconds=send_timeout,
    )
    return result
