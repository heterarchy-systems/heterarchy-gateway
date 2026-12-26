"""Low-level strictly typed asyncio RESP2 wire framing and cancellation-safe TCP helpers."""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote, urlsplit

import anyio

from app.shared.ingredient_element.gateway.redis_cache_enums import (
    RedisPoolBudgetEnum,
    RedisRespCommandEnum,
)

type RespValue = str | int | list[RespValue] | None

WRITER_CLOSE_TIMEOUT_SECONDS: Final[float] = (
    float(RedisPoolBudgetEnum.WRITER_CLOSE_TIMEOUT_MS) / 1000.0
)
MAX_RESP_BULK_BYTES: Final[int] = 16 * 1024 * 1024
MAX_RESP_ARRAY_LEN: Final[int] = 4096
MAX_RESP_DEPTH: Final[int] = 8


class RedisRespError(Exception):
    """Raised when Redis returns an error frame or TCP transport fails."""


def require_positive_int(*, value: int, label: str) -> int:
    """Validate that an integer TTL, limit, window, or budget is strictly positive.

    Args:
        value: Integer parameter to check.
        label: Parameter name included in ValueError messages.
    Return:
        Validated positive integer value.
    """
    if value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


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
    try:
        raw = await reader.readuntil(b"\r\n")
    except asyncio.LimitOverrunError as error:
        raise RedisRespError("RESP header line exceeded StreamReader buffer limit") from error
    if len(raw) < 2 or not raw.endswith(b"\r\n"):
        raise RedisRespError("Truncated RESP line from Redis")
    result = raw[:-2]
    return result


def _parse_resp_int(*, payload: bytes, label: str) -> int:
    """Parse an ASCII integer RESP header payload into an int, failing closed as RedisRespError.

    Args:
        payload: Raw RESP header bytes following the type prefix byte.
        label: Frame type label used in error messages.
    Return:
        Parsed integer value.
    """
    try:
        parsed = int(payload.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as error:
        raise RedisRespError(f"Invalid RESP {label} integer header") from error
    return parsed


async def read_resp_frame(*, reader: asyncio.StreamReader, _depth: int = 0) -> RespValue:
    """Read and decode a single bounded RESP2 frame from Redis.

    Args:
        reader: Connected asyncio StreamReader.
        _depth: Internal array nesting depth counter bounded by MAX_RESP_DEPTH.
    Return:
        Decoded RespValue (str, int, None, or nested list).
    """
    if _depth > MAX_RESP_DEPTH:
        raise RedisRespError(f"RESP array nesting depth exceeded limit ({MAX_RESP_DEPTH})")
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
        return _parse_resp_int(payload=payload, label="integer")
    if prefix == b"$":
        length = _parse_resp_int(payload=payload, label="bulk-string")
        if length < 0:
            return None
        if length > MAX_RESP_BULK_BYTES:
            raise RedisRespError(
                f"RESP bulk string length {length} exceeds maximum ({MAX_RESP_BULK_BYTES} bytes)"
            )
        body = await reader.readexactly(length + 2)
        if not body.endswith(b"\r\n"):
            raise RedisRespError("Malformed RESP bulk string terminator")
        return body[:-2].decode("utf-8", errors="replace")
    if prefix == b"*":
        count = _parse_resp_int(payload=payload, label="array")
        if count < 0:
            return None
        if count > MAX_RESP_ARRAY_LEN:
            raise RedisRespError(
                f"RESP array length {count} exceeds maximum ({MAX_RESP_ARRAY_LEN} elements)"
            )
        items: list[RespValue] = []
        for _ in range(count):
            items.append(await read_resp_frame(reader=reader, _depth=_depth + 1))
        return items
    raise RedisRespError(f"Unsupported RESP frame prefix: {prefix!r}")


def bounded_close_timeout(*, timeout_seconds: float) -> float:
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
    re-cancellation.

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

    bounded_timeout = bounded_close_timeout(timeout_seconds=timeout_seconds)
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

    if pending_cancel is not None:
        raise pending_cancel


async def close_writer_after_handshake_failure(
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
            timeout_seconds=bounded_close_timeout(timeout_seconds=timeout_seconds),
        )
    except asyncio.CancelledError:
        raise original_error from None


async def open_authenticated_socket(
    *,
    endpoint: RedisEndpoint,
    timeout_seconds: float,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect to Redis and run AUTH / SELECT handshakes when configured.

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
            writer.write(encode_resp_command(parts=(RedisRespCommandEnum.AUTH, endpoint.password)))
            await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
            await asyncio.wait_for(read_resp_frame(reader=reader), timeout=timeout_seconds)
        if endpoint.db_index > 0:
            writer.write(
                encode_resp_command(parts=(RedisRespCommandEnum.SELECT, str(endpoint.db_index)))
            )
            await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
            await asyncio.wait_for(read_resp_frame(reader=reader), timeout=timeout_seconds)
    except BaseException as error:
        await close_writer_after_handshake_failure(
            writer=writer,
            original_error=error,
            timeout_seconds=timeout_seconds,
        )
        raise
    result = (reader, writer)
    return result


def is_connection_reusable(
    *,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> bool:
    """Check whether an idle pooled TCP stream pair appears healthy and open.

    Args:
        reader: Pooled asyncio StreamReader.
        writer: Pooled asyncio StreamWriter.
    Return:
        True when neither EOF nor writer closure has been observed.
    """
    result = not writer.is_closing() and not reader.at_eof()
    return result
