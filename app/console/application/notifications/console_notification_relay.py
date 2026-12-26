"""SSE relay forwarding live Redis Pub/Sub notification events with snapshot overlap convergence."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.console.application.notifications.console_notification_app import (
    ConsoleNotificationReadApplication,
)
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationPubSubEvent,
)
from app.console.utils.notification_cas_utils import (
    load_item_store_state,
    read_notification_revision,
)
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
)
from app.console.utils.redis_resp_client import iter_pubsub_messages, open_pubsub_subscription
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationEventKindEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import WRITER_CLOSE_TIMEOUT_SECONDS, close_stream_writer
from app.shared.sse.sse_streaming import (
    SSE_KEEPALIVE_BYTES,
    DeadlineStreamingResponse,
    encode_sse_frame,
)

_KEEPALIVE_SECONDS = float(ConsoleNotificationBudgetEnum.SSE_KEEPALIVE_SECONDS)


@dataclass(frozen=True, slots=True, kw_only=True)
class _NotificationSnapshot:
    """One SNAPSHOT frame sent to the client and the state needed to dedupe later events."""

    frame: bytes
    revision: int
    redis_connected: bool
    taken_at_ms: int
    item_keys: set[tuple[str, int]]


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
    namespace: NotificationRecipientNamespace,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
) -> bool:
    """Suppress a CREATED frame from the subscribe-to-snapshot overlap window if already deleted.

    Args:
        parsed: Validated Pub/Sub notification event.
        snapshot_taken_ms: Epoch millisecond timestamp captured right after SNAPSHOT load.
        namespace: Target recipient namespace.
        timeout_seconds: Redis socket command timeout.
        redis_pool: Shared RedisConnectionPool for socket reuse.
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
            notif_id=parsed.item.id,
            dedupe_key=parsed.item.dedupe_key,
            namespace=namespace,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
        )
    except Exception:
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
    """
    if parsed.kind == ConsoleNotificationEventKindEnum.CREATED and parsed.item is not None:
        snapshot_keys.add((parsed.item.id, parsed.item.created_at_ms))
    elif parsed.kind == ConsoleNotificationEventKindEnum.DELETED and parsed.deleted_id is not None:
        to_remove = [pair for pair in snapshot_keys if pair[0] == parsed.deleted_id]
        for pair in to_remove:
            snapshot_keys.discard(pair)
    elif parsed.kind == ConsoleNotificationEventKindEnum.CLEARED:
        snapshot_keys.clear()


async def _take_snapshot(
    *,
    application: ConsoleNotificationReadApplication,
) -> _NotificationSnapshot:
    """Load the active notifications and encode them as one SNAPSHOT frame.

    Args:
        application: Notification reader bound to the subscribed recipient.
    Return:
        Encoded frame with the revision and item keys it covers.
    """
    response, revision = await application.list_notifications_with_revision()
    taken_at_ms = now_epoch_ms()
    event = ConsoleNotificationPubSubEvent(
        kind=ConsoleNotificationEventKindEnum.SNAPSHOT,
        revision=revision,
        timestampMs=taken_at_ms,
        redisConnected=response.redis_connected,
        item=None,
        items=response.items,
        deletedId=None,
    )
    snapshot = _NotificationSnapshot(
        frame=encode_sse_frame(
            event="notification",
            data=event.model_dump_json(by_alias=True),
            event_id=None,
            retry_ms=None,
            max_frame_bytes=int(ConsoleNotificationBudgetEnum.SSE_MAX_FRAME_BYTES),
        ),
        revision=revision,
        redis_connected=response.redis_connected,
        taken_at_ms=taken_at_ms,
        item_keys={(item.id, item.created_at_ms) for item in response.items},
    )
    return snapshot


async def _iter_notification_pubsub_sse(
    *,
    orchestration_calling: OrchestrationCalling,
    redis_pool: RedisConnectionPool,
    recipient_id: str,
) -> AsyncIterator[bytes]:
    """Subscribe to Redis Pub/Sub BEFORE taking the 3-day snapshot, then stream converged frames.

    Args:
        orchestration_calling: Orchestration client for missed-completion recovery.
        redis_pool: Shared RedisConnectionPool reused for snapshots and keepalive revision polls.
        recipient_id: Opaque recipient scope isolating Redis keys and Pub/Sub channel.
    Return:
        Async iterator of encoded UTF-8 SSE frames and keepalive comments.
    """
    namespace = build_recipient_namespace(recipient_id=recipient_id)
    channel = namespace.pubsub_channel
    connect_timeout = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0

    reader: asyncio.StreamReader | None = None
    writer: asyncio.StreamWriter | None = None
    try:
        try:
            reader, writer = await open_pubsub_subscription(
                endpoint=redis_pool.config.endpoint,
                channel=channel,
                connect_timeout_seconds=connect_timeout,
            )
        except Exception:
            reader = None
            writer = None

        pooled_app = ConsoleNotificationReadApplication(
            orchestration_calling=orchestration_calling,
            redis_pool=redis_pool,
            recipient_id=recipient_id,
        )
        snapshot = await _take_snapshot(application=pooled_app)
        yield snapshot.frame
        if reader is None or writer is None or not snapshot.redis_connected:
            return

        last_seen_rev = snapshot.revision
        try:
            async for raw_payload in iter_pubsub_messages(
                reader=reader,
                channel=channel,
                poll_timeout_seconds=_KEEPALIVE_SECONDS,
            ):
                if raw_payload is None:
                    remote_rev = await read_notification_revision(
                        namespace=namespace,
                        timeout_seconds=connect_timeout,
                        redis_pool=redis_pool,
                    )
                    if remote_rev == last_seen_rev:
                        yield SSE_KEEPALIVE_BYTES
                        continue
                    parsed = None
                else:
                    try:
                        parsed = ConsoleNotificationPubSubEvent.model_validate_json(raw_payload)
                    except ValueError:
                        parsed = None

                if parsed is not None and parsed.revision <= last_seen_rev:
                    continue
                if raw_payload is None or parsed is None or parsed.revision > last_seen_rev + 1:
                    snapshot = await _take_snapshot(application=pooled_app)
                    last_seen_rev = snapshot.revision
                    yield snapshot.frame
                    continue

                if _should_skip_snapshot_duplicate(parsed=parsed, snapshot_keys=snapshot.item_keys):
                    continue
                if await _should_suppress_stale_overlap_create(
                    parsed=parsed,
                    snapshot_taken_ms=snapshot.taken_at_ms,
                    namespace=namespace,
                    timeout_seconds=connect_timeout,
                    redis_pool=redis_pool,
                ):
                    continue

                _apply_live_event_to_snapshot_keys(parsed=parsed, snapshot_keys=snapshot.item_keys)
                last_seen_rev = parsed.revision
                yield encode_sse_frame(
                    event="notification",
                    data=raw_payload,
                    max_frame_bytes=int(ConsoleNotificationBudgetEnum.SSE_MAX_FRAME_BYTES),
                    event_id=None,
                    retry_ms=None,
                )
        except Exception:
            return
    finally:
        await close_stream_writer(
            writer=writer,
            timeout_seconds=min(connect_timeout, WRITER_CLOSE_TIMEOUT_SECONDS),
        )


def open_notification_pubsub_response(
    *,
    orchestration_calling: OrchestrationCalling,
    redis_pool: RedisConnectionPool,
    recipient_id: str,
) -> DeadlineStreamingResponse:
    """Create a bounded text/event-stream response subscribed to Redis Pub/Sub.

    Args:
        orchestration_calling: Orchestration client for missed-completion recovery.
        redis_pool: Shared RedisConnectionPool reused for snapshots and keepalive polls.
        recipient_id: Opaque recipient scope isolating Redis keys and Pub/Sub channel.
    Return:
        DeadlineStreamingResponse streaming live notification events.
    """
    send_timeout = float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0
    result = DeadlineStreamingResponse(
        body=_iter_notification_pubsub_sse(
            orchestration_calling=orchestration_calling,
            redis_pool=redis_pool,
            recipient_id=recipient_id,
        ),
        send_timeout_seconds=send_timeout,
        on_close=None,
    )
    return result
