"""Dedicated-socket Redis Pub/Sub subscription for Console notifications."""

import asyncio
from collections.abc import AsyncIterator

from app.shared.redis.resp_wire import (
    RedisEndpoint,
    RedisRespError,
    RespValue,
    close_writer_after_handshake_failure,
    encode_resp_command,
    open_authenticated_socket,
    read_resp_frame,
)


def _extract_pubsub_message(*, frame: RespValue, channel: str) -> str | None:
    """Extract the UTF-8 payload when a RESP frame is a matching Pub/Sub message.

    Args:
        frame: Decoded RESP frame from a subscribed socket.
        channel: Expected Redis Pub/Sub channel name.
    Return:
        Published string payload when matched, otherwise None.
    """
    if not isinstance(frame, list) or len(frame) != 3:
        return None
    frame_kind, frame_channel, frame_payload = frame[0], frame[1], frame[2]
    if frame_kind == "message" and frame_channel == channel and isinstance(frame_payload, str):
        return frame_payload
    return None


def _validate_subscribe_confirmation(*, frame: RespValue, channel: str) -> None:
    """Verify Redis confirmed SUBSCRIBE membership for the expected channel.

    Args:
        frame: First RESP frame returned after issuing SUBSCRIBE.
        channel: Expected Redis Pub/Sub channel name.
    Return:
        None when subscription acknowledgement matches; raises RedisRespError otherwise.
    """
    if (
        not isinstance(frame, list)
        or len(frame) < 3
        or frame[0] != "subscribe"
        or frame[1] != channel
        or not isinstance(frame[2], int)
        or frame[2] < 1
    ):
        raise RedisRespError(f"Redis did not confirm SUBSCRIBE for channel {channel}")


async def open_pubsub_subscription(
    *,
    endpoint: RedisEndpoint,
    channel: str,
    connect_timeout_seconds: float,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open an authenticated Redis socket and verify initial SUBSCRIBE confirmation.

    Owns ``writer`` until return: any ``BaseException`` (including ``CancelledError``)
    during AUTH, SELECT, or SUBSCRIBE closes the writer cleanly before re-raising.

    Args:
        endpoint: Target Redis TCP endpoint.
        channel: Redis Pub/Sub channel to SUBSCRIBE to.
        connect_timeout_seconds: Initial TCP connect/subscribe timeout in seconds.
    Return:
        Connected `(reader, writer)` pair ready to receive Pub/Sub messages.
    """
    reader, writer = await open_authenticated_socket(
        endpoint=endpoint,
        timeout_seconds=connect_timeout_seconds,
    )
    try:
        writer.write(encode_resp_command(parts=("SUBSCRIBE", channel)))
        await asyncio.wait_for(writer.drain(), timeout=connect_timeout_seconds)
        ack = await asyncio.wait_for(
            read_resp_frame(reader=reader),
            timeout=connect_timeout_seconds,
        )
        _validate_subscribe_confirmation(frame=ack, channel=channel)
    except BaseException as error:
        await close_writer_after_handshake_failure(
            writer=writer,
            original_error=error,
            timeout_seconds=connect_timeout_seconds,
        )
        raise
    result = (reader, writer)
    return result


async def iter_pubsub_messages(
    *,
    reader: asyncio.StreamReader,
    channel: str,
    poll_timeout_seconds: float,
) -> AsyncIterator[str | None]:
    """Yield messages from a subscribed socket, or None after each idle ``poll_timeout_seconds``.

    The caller owns the socket and closes it.
    """
    while True:
        try:
            frame = await asyncio.wait_for(
                read_resp_frame(reader=reader),
                timeout=poll_timeout_seconds,
            )
        except TimeoutError:
            yield None
            continue
        payload = _extract_pubsub_message(frame=frame, channel=channel)
        if payload is not None:
            yield payload
