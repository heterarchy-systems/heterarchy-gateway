"""Minimal strictly typed asyncio RESP2 client for Redis commands and Pub/Sub."""

import asyncio
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote, urlsplit

import anyio

type RespValue = str | int | list[RespValue] | None

WRITER_CLOSE_TIMEOUT_SECONDS: Final[float] = 0.5


class RedisRespError(Exception):
    """Raised when Redis returns an error frame or TCP transport fails."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RedisEndpoint:
    """Parsed TCP connection parameters from a redis:// URL."""

    host: str
    port: int
    db_index: int
    password: str | None


def parse_redis_endpoint(*, redis_url: str) -> RedisEndpoint:
    """Parse a redis:// URL into host, port, logical DB index, and optional password.

    Args:
        redis_url: Validated redis:// URL string.
    Return:
        Immutable RedisEndpoint configuration.
    """
    parsed = urlsplit(redis_url.strip())
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port if parsed.port is not None else 6379
    raw_path = parsed.path.lstrip("/").strip()
    db_index = int(raw_path) if raw_path.isdigit() else 0
    password = unquote(parsed.password) if parsed.password is not None else None
    result = RedisEndpoint(
        host=host,
        port=port,
        db_index=db_index,
        password=password,
    )
    return result


def encode_resp_command(*, parts: Sequence[str]) -> bytes:
    """Encode one Redis command sequence into a binary RESP2 array frame.

    Args:
        parts: Command verb followed by string arguments.
    Return:
        UTF-8 RESP2 wire bytes.
    """
    chunks: list[bytes] = [f"*{len(parts)}\r\n".encode("ascii")]
    for part in parts:
        encoded = part.encode("utf-8")
        chunks.append(f"${len(encoded)}\r\n".encode("ascii"))
        chunks.append(encoded)
        chunks.append(b"\r\n")
    result = b"".join(chunks)
    return result


async def _read_crlf_line(*, reader: asyncio.StreamReader) -> bytes:
    """Read a single CRLF-terminated RESP header line.

    Args:
        reader: Connected asyncio StreamReader.
    Return:
        Line payload stripped of trailing CRLF.
    """
    raw = await reader.readuntil(b"\r\n")
    if len(raw) < 2 or not raw.endswith(b"\r\n"):
        raise RedisRespError("Truncated RESP line from Redis")
    result = raw[:-2]
    return result


async def read_resp_frame(*, reader: asyncio.StreamReader) -> RespValue:
    """Read and decode a single RESP2 frame from Redis.

    Args:
        reader: Connected asyncio StreamReader.
    Return:
        Decoded RespValue (str, int, None, or nested list).
    """
    line = await _read_crlf_line(reader=reader)
    if not line:
        raise RedisRespError("Empty RESP frame from Redis")
    prefix = line[:1]
    payload = line[1:]
    if prefix == b"+":
        return payload.decode("utf-8", errors="replace")
    if prefix == b"-":
        raise RedisRespError(payload.decode("utf-8", errors="replace"))
    if prefix == b":":
        return int(payload.decode("ascii"))
    if prefix == b"$":
        length = int(payload.decode("ascii"))
        if length < 0:
            return None
        body = await reader.readexactly(length + 2)
        return body[:-2].decode("utf-8", errors="replace")
    if prefix == b"*":
        count = int(payload.decode("ascii"))
        if count < 0:
            return None
        items: list[RespValue] = []
        for _ in range(count):
            items.append(await read_resp_frame(reader=reader))
        return items
    raise RedisRespError(f"Unsupported RESP frame prefix: {prefix!r}")


def _bounded_close_timeout(*, timeout_seconds: float) -> float:
    """Clamp a writer close timeout to the positive WRITER_CLOSE_TIMEOUT_SECONDS ceiling.

    Args:
        timeout_seconds: Caller-provided operation timeout in seconds.
    Return:
        Positive bounded wait_closed timeout in seconds.
    """
    if timeout_seconds <= 0.0:
        return WRITER_CLOSE_TIMEOUT_SECONDS
    result = min(timeout_seconds, WRITER_CLOSE_TIMEOUT_SECONDS)
    return result


async def close_stream_writer(
    *,
    writer: asyncio.StreamWriter | None,
    timeout_seconds: float = WRITER_CLOSE_TIMEOUT_SECONDS,
) -> None:
    """Idempotently close a StreamWriter and await ``wait_closed()`` within a time bound.

    Safe to call multiple times or with ``None``. Uses an owned task + ``anyio.CancelScope``
    shield + re-cancellation deferral loop so disconnects and re-cancellations still finish
    and join ``wait_closed()`` up to ``timeout_seconds``, then re-propagate any observed
    re-cancellation. Joining a non-cooperative task cannot enforce an absolute wall-clock
    upper bound.

    Args:
        writer: StreamWriter to close, or None when no socket was handed over.
        timeout_seconds: Bounded wait budget for ``writer.wait_closed()`` in seconds.
    Return:
        None.
    """
    if writer is None:
        return
    try:
        if not writer.is_closing():
            writer.close()
    except OSError:
        return

    bounded_timeout = _bounded_close_timeout(timeout_seconds=timeout_seconds)
    deadline = time.monotonic() + bounded_timeout
    pending_cancel: asyncio.CancelledError | None = None
    wait_task: asyncio.Task[None] = asyncio.create_task(writer.wait_closed())
    try:
        with anyio.CancelScope(shield=True):
            while not wait_task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                try:
                    await asyncio.wait({wait_task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not wait_task.done():
            wait_task.cancel()
            with anyio.CancelScope(shield=True):
                while not wait_task.done():
                    try:
                        await asyncio.wait({wait_task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if not wait_task.cancelled():
        task_error = wait_task.exception()
        if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
            raise task_error
        # Expected socket teardown errors (OSError/TimeoutError) are safe to ignore on close.

    if pending_cancel is not None:
        raise pending_cancel


async def _close_writer_after_handshake_failure(
    *,
    writer: asyncio.StreamWriter,
    original_error: BaseException,
    timeout_seconds: float,
) -> None:
    """Close an acquired writer and preserve the original handshake exception.

    Args:
        writer: Newly opened StreamWriter owned by the acquirer until return.
        original_error: Original exception or CancelledError that interrupted handshake.
        timeout_seconds: Handshake timeout used to bound ``wait_closed()``.
    Return:
        None, or re-raises ``original_error`` after the writer close attempt completes.
    """
    try:
        await close_stream_writer(
            writer=writer,
            timeout_seconds=_bounded_close_timeout(timeout_seconds=timeout_seconds),
        )
    except asyncio.CancelledError:
        raise original_error from None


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
        await _close_writer_after_handshake_failure(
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
            timeout_seconds=_bounded_close_timeout(timeout_seconds=self._timeout_seconds),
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
) -> list[RespValue]:
    """Execute one or more Redis commands in a single pipelined TCP exchange.

    Args:
        endpoint: Target Redis TCP endpoint.
        commands: Sequence of Redis command argument tuples.
        timeout_seconds: Bounded socket timeout in seconds.
    Return:
        List of decoded RESP replies matching each command in order.
    """
    if not commands:
        return []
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
        await _close_writer_after_handshake_failure(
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
            timeout_seconds=_bounded_close_timeout(timeout_seconds=connect_timeout_seconds),
        )
