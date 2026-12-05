"""Minimal strictly typed asyncio RESP2 client for Console notification commands and Pub/Sub."""

import asyncio
from collections.abc import AsyncIterator, Sequence

from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import (
    WRITER_CLOSE_TIMEOUT_SECONDS,
    RedisEndpoint,
    RedisRespError,
    RespValue,
    bounded_close_timeout,
    close_stream_writer,
    close_writer_after_handshake_failure,
    encode_resp_command,
    parse_redis_endpoint,
    read_resp_frame,
)

__all__ = [
    "WRITER_CLOSE_TIMEOUT_SECONDS",
    "RedisEndpoint",
    "RedisRespError",
    "RedisSession",
    "RespValue",
    "_open_authenticated_socket",
    "close_stream_writer",
    "encode_resp_command",
    "execute_redis_pipeline",
    "iter_pubsub_messages",
    "open_pubsub_subscription",
    "open_redis_session",
    "parse_redis_endpoint",
    "read_resp_frame",
    "stream_redis_pubsub_channel",
]


async def _open_authenticated_socket(
    *,
    endpoint: RedisEndpoint,
    timeout_seconds: float,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect to Redis and run AUTH / SELECT handshakes when configured.

    Owns ``writer`` until return: any ``BaseException`` (including ``CancelledError``)
    during AUTH or SELECT closes the writer cleanly before re-raising the original error.

    Args:
        endpoint: Target Redis TCP endpoint.
        timeout_seconds: Per-handshake timeout in seconds.
    Return:
        Connected StreamReader and StreamWriter pair.
    """
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(endpoint.host, endpoint.port),
        timeout=timeout_seconds,
    )
    try:
        if endpoint.password is not None:
            writer.write(encode_resp_command(parts=("AUTH", endpoint.password)))
            await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
            await asyncio.wait_for(read_resp_frame(reader=reader), timeout=timeout_seconds)
        if endpoint.db_index > 0:
            writer.write(encode_resp_command(parts=("SELECT", str(endpoint.db_index))))
            await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
            await asyncio.wait_for(read_resp_frame(reader=reader), timeout=timeout_seconds)
    except BaseException as error:
        await close_writer_after_handshake_failure(
            writer=writer,
            original_error=error,
            timeout_seconds=timeout_seconds,
        )
        raise
    return reader, writer


class RedisSession:
    """Single-connection RESP2 session supporting WATCH / MULTI / EXEC transactions."""

    def __init__(
        self,
        *,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        timeout_seconds: float,
    ) -> None:
        """Bind an authenticated Redis TCP stream pair and command timeout.

        Args:
            reader: Connected asyncio StreamReader.
            writer: Connected asyncio StreamWriter.
            timeout_seconds: Bounded timeout applied to each command round-trip.
        Return:
            None.
        """
        self._reader = reader
        self._writer = writer
        self._timeout_seconds = timeout_seconds

    async def execute_pipeline(
        self,
        *,
        commands: Sequence[Sequence[str]],
    ) -> list[RespValue]:
        """Send one or more commands over this connection and decode replies in order.

        Args:
            commands: Ordered sequence of RESP command argument tuples.
        Return:
            Decoded RESP replies corresponding 1:1 with ``commands``.
        """
        if not commands:
            empty: list[RespValue] = []
            return empty
        outbound = b"".join(encode_resp_command(parts=cmd) for cmd in commands)
        self._writer.write(outbound)
        await asyncio.wait_for(self._writer.drain(), timeout=self._timeout_seconds)
        replies: list[RespValue] = []
        for _ in commands:
            reply = await asyncio.wait_for(
                read_resp_frame(reader=self._reader),
                timeout=self._timeout_seconds,
            )
            replies.append(reply)
        result = replies
        return result

    async def execute_command(self, *, parts: Sequence[str]) -> RespValue:
        """Execute a single RESP command on this connection and return its decoded reply.

        Args:
            parts: Command verb followed by string arguments.
        Return:
            Decoded RespValue reply.
        """
        replies = await self.execute_pipeline(commands=(parts,))
        result = replies[0] if replies else None
        return result

    async def aclose(self) -> None:
        """Close the underlying TCP socket cleanly.

        Args:
            None.
        Return:
            None.
        """
        await close_stream_writer(
            writer=self._writer,
            timeout_seconds=bounded_close_timeout(timeout_seconds=self._timeout_seconds),
        )


async def open_redis_session(
    *,
    endpoint: RedisEndpoint,
    timeout_seconds: float,
) -> RedisSession:
    """Open an authenticated single-connection RedisSession for transactional commands.

    Args:
        endpoint: Target Redis TCP endpoint.
        timeout_seconds: Bounded socket timeout in seconds.
    Return:
        Connected RedisSession ready for WATCH / MULTI / EXEC exchanges.
    """
    reader, writer = await _open_authenticated_socket(
        endpoint=endpoint,
        timeout_seconds=timeout_seconds,
    )
    session = RedisSession(
        reader=reader,
        writer=writer,
        timeout_seconds=timeout_seconds,
    )
    return session


async def execute_redis_pipeline(
    *,
    endpoint: RedisEndpoint,
    commands: Sequence[Sequence[str]],
    timeout_seconds: float,
    redis_pool: RedisConnectionPool | None = None,
) -> list[RespValue]:
    """Execute one or more Redis commands in a single pipelined TCP exchange.

    Reuses ``redis_pool`` when supplied for the matching endpoint; otherwise opens and closes
    an ephemeral RedisSession.

    Args:
        endpoint: Target Redis TCP endpoint.
        commands: Sequence of Redis command argument tuples.
        timeout_seconds: Bounded socket timeout in seconds.
        redis_pool: Optional shared RedisConnectionPool for socket reuse.
    Return:
        List of decoded RESP replies matching each command in order.
    """
    if not commands:
        return []
    if redis_pool is not None and redis_pool.config.endpoint == endpoint:
        pooled_replies = await redis_pool.execute_pipeline(
            commands=commands,
            timeout_seconds=timeout_seconds,
        )
        return pooled_replies
    session = await open_redis_session(endpoint=endpoint, timeout_seconds=timeout_seconds)
    try:
        replies = await session.execute_pipeline(commands=commands)
        return replies
    finally:
        await session.aclose()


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
    reader, writer = await _open_authenticated_socket(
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
    writer: asyncio.StreamWriter,
    channel: str,
    poll_timeout_seconds: float,
    close_on_exit: bool = True,
) -> AsyncIterator[str | None]:
    """Read messages from an already-subscribed Redis Pub/Sub socket.

    When ``close_on_exit`` is False, the caller owns ``writer`` exclusively (single-owner
    relay pattern) and is responsible for closing it in its outermost ``try/finally``.

    Args:
        reader: Subscribed TCP stream reader.
        writer: Subscribed TCP stream writer.
        channel: Expected Redis Pub/Sub channel name.
        poll_timeout_seconds: Idle read timeout before yielding None for SSE keepalive.
        close_on_exit: When True, close ``writer`` via ``close_stream_writer`` on exit.
    Return:
        Async iterator yielding UTF-8 message payloads or None keepalive ticks.
    """
    try:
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
    finally:
        if close_on_exit:
            await close_stream_writer(writer=writer)


async def stream_redis_pubsub_channel(
    *,
    endpoint: RedisEndpoint,
    channel: str,
    connect_timeout_seconds: float,
    poll_timeout_seconds: float,
) -> AsyncIterator[str | None]:
    """Subscribe to one Redis Pub/Sub channel and yield messages or None on heartbeat timeout.

    Args:
        endpoint: Target Redis TCP endpoint.
        channel: Redis Pub/Sub channel to SUBSCRIBE to.
        connect_timeout_seconds: Initial TCP connect/subscribe timeout in seconds.
        poll_timeout_seconds: Idle read timeout before yielding None for SSE keepalive.
    Return:
        Async iterator yielding UTF-8 message payloads or None keepalive ticks.
    """
    reader, writer = await open_pubsub_subscription(
        endpoint=endpoint,
        channel=channel,
        connect_timeout_seconds=connect_timeout_seconds,
    )
    try:
        async for payload in iter_pubsub_messages(
            reader=reader,
            writer=writer,
            channel=channel,
            poll_timeout_seconds=poll_timeout_seconds,
            close_on_exit=False,
        ):
            yield payload
    finally:
        await close_stream_writer(
            writer=writer,
            timeout_seconds=bounded_close_timeout(timeout_seconds=connect_timeout_seconds),
        )
