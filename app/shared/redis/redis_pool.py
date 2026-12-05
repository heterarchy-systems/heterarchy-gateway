"""Bounded async RESP2 TCP connection pool with stale-EOF recovery and namespace prefixing."""

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

from app.shared.ingredient_element.gateway.redis_cache_enums import (
    RedisKeyPrefixEnum,
    RedisPoolBudgetEnum,
)
from app.shared.redis.resp_wire import (
    RedisEndpoint,
    RedisRespError,
    RespValue,
    bounded_close_timeout,
    close_stream_writer,
    close_writer_after_handshake_failure,
    encode_resp_command,
    is_connection_reusable,
    open_authenticated_socket,
    parse_redis_endpoint,
    read_resp_frame,
)

_DEFAULT_CONNECT_TIMEOUT_SECONDS = float(RedisPoolBudgetEnum.DEFAULT_CONNECT_TIMEOUT_MS) / 1000.0
_DEFAULT_COMMAND_TIMEOUT_SECONDS = float(RedisPoolBudgetEnum.DEFAULT_COMMAND_TIMEOUT_MS) / 1000.0


class _StaleIdleSocketError(Exception):
    """Internal marker indicating an idle pooled socket hit EOF before any reply bytes arrived."""


@dataclass(frozen=True, slots=True, kw_only=True)
class _PooledSocket:
    """Immutable holder tracking one authenticated Redis TCP stream pair in the pool."""

    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter


class _PoolState:
    """Mutable runtime counters and idle queue owned exclusively by one RedisConnectionPool."""

    __slots__ = (
        "closed",
        "created_connections",
        "idle",
        "reused_connections",
        "stale_retries",
    )

    def __init__(
        self,
        *,
        idle: deque[_PooledSocket],
        closed: bool,
        created_connections: int,
        reused_connections: int,
        stale_retries: int,
    ) -> None:
        """Initialize mutable connection pool counters and idle deque.

        Args:
            idle: Deque storing idle reusable sockets.
            closed: Whether the pool has been closed.
            created_connections: Total newly opened TCP sockets.
            reused_connections: Total checkouts served from idle sockets.
            stale_retries: Total pre-reply stale EOF retries performed.
        Return:
            None.
        """
        self.idle = idle
        self.closed = closed
        self.created_connections = created_connections
        self.reused_connections = reused_connections
        self.stale_retries = stale_retries


@dataclass(frozen=True, slots=True, kw_only=True)
class RedisPoolConfig:
    """Immutable validated settings governing one RedisConnectionPool instance."""

    redis_url: str
    endpoint: RedisEndpoint
    max_size: int
    connect_timeout_seconds: float
    command_timeout_seconds: float
    key_prefix: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class RedisPoolMetrics:
    """Point-in-time observability snapshot of pooled Redis socket reuse and lifecycle."""

    idle_connections: int
    created_connections: int
    reused_connections: int
    stale_retries: int
    closed: bool


def _build_pool_config(
    *,
    redis_url: str,
    max_size: int,
    connect_timeout_seconds: float,
    command_timeout_seconds: float,
    key_prefix: str,
    enabled: bool,
) -> RedisPoolConfig:
    """Validate and construct immutable RedisPoolConfig parameters.

    Args:
        redis_url: Validated redis:// endpoint URL string.
        max_size: Positive upper bound on concurrent pooled TCP sockets.
        connect_timeout_seconds: Positive TCP connect/AUTH/SELECT timeout in seconds.
        command_timeout_seconds: Positive default per-command round-trip timeout in seconds.
        key_prefix: Namespace prefix applied by high-level stores (e.g. ``heterarchy:``).
        enabled: When False, pool refuses connections immediately for isolated tests.
    Return:
        Validated RedisPoolConfig instance.
    """
    if max_size < 1:
        raise ValueError("Redis pool max_size must be >= 1")
    if connect_timeout_seconds <= 0.0:
        raise ValueError("Redis pool connect_timeout_seconds must be > 0")
    if command_timeout_seconds <= 0.0:
        raise ValueError("Redis pool command_timeout_seconds must be > 0")
    if "\x00" in key_prefix:
        raise ValueError("Redis key_prefix must not contain NUL bytes")
    endpoint = parse_redis_endpoint(redis_url=redis_url)
    result = RedisPoolConfig(
        redis_url=redis_url,
        endpoint=endpoint,
        max_size=max_size,
        connect_timeout_seconds=connect_timeout_seconds,
        command_timeout_seconds=command_timeout_seconds,
        key_prefix=key_prefix,
        enabled=enabled,
    )
    return result


def _format_prefixed_key(*, key_prefix: str, key: str) -> str:
    """Validate a logical Redis key and prepend the pool namespace prefix when configured.

    Args:
        key_prefix: Pool namespace prefix (may be empty).
        key: Non-blank logical cache or coordination key.
    Return:
        Namespaced Redis wire key string.
    """
    cleaned = key.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Redis key must be non-empty without NUL bytes")
    if not key_prefix:
        return cleaned
    if cleaned.startswith(key_prefix):
        return cleaned
    result = f"{key_prefix}{cleaned}"
    return result


def _resolve_timeout(*, override: float | None, default: float) -> float:
    """Resolve an optional positive timeout override against the pool default.

    Args:
        override: Optional per-call timeout override in seconds.
        default: Positive pool default timeout in seconds.
    Return:
        Positive effective timeout in seconds.
    """
    if override is None:
        return default
    if override <= 0.0:
        raise ValueError("Redis command timeout_seconds must be > 0")
    return override


async def _write_and_read_pipeline(
    *,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    commands: Sequence[Sequence[str]],
    timeout_seconds: float,
    detect_stale_before_reply: bool,
) -> list[RespValue]:
    """Send pipelined RESP2 commands over one socket and decode replies in strict order.

    Args:
        reader: Connected asyncio StreamReader.
        writer: Connected asyncio StreamWriter.
        commands: Non-empty ordered sequence of RESP2 command argument sequences.
        timeout_seconds: Per-phase timeout applied to drain and each frame read.
        detect_stale_before_reply: When True, convert pre-reply EOF/reset into _StaleIdleSocketError.
    Return:
        Decoded RespValue list matching ``commands`` 1:1.
    """
    outbound = b"".join(encode_resp_command(parts=cmd) for cmd in commands)
    try:
        writer.write(outbound)
        await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
    except OSError as error:
        if detect_stale_before_reply:
            raise _StaleIdleSocketError("Idle pooled Redis socket failed before reply") from error
        raise RedisRespError(f"Redis write failed: {error}") from error

    replies: list[RespValue] = []
    for index in range(len(commands)):
        try:
            reply = await asyncio.wait_for(
                read_resp_frame(reader=reader),
                timeout=timeout_seconds,
            )
        except asyncio.IncompleteReadError as error:
            if detect_stale_before_reply and index == 0 and len(error.partial) == 0:
                raise _StaleIdleSocketError(
                    "Idle pooled Redis socket hit EOF before any reply bytes"
                ) from error
            raise RedisRespError("Unexpected EOF reading Redis RESP2 frame") from error
        except OSError as error:
            if detect_stale_before_reply and index == 0:
                raise _StaleIdleSocketError(
                    "Idle pooled Redis socket reset before any reply bytes"
                ) from error
            raise RedisRespError(f"Redis read failed: {error}") from error
        replies.append(reply)
    return replies


async def _open_pooled_socket(*, config: RedisPoolConfig) -> _PooledSocket:
    """Open one authenticated TCP socket and normalize connect transport failures to RedisRespError.

    Args:
        config: Immutable pool settings supplying endpoint and connect timeout.
    Return:
        Connected _PooledSocket ready for RESP2 commands.
    """
    try:
        reader, writer = await open_authenticated_socket(
            endpoint=config.endpoint,
            timeout_seconds=config.connect_timeout_seconds,
        )
    except (OSError, TimeoutError) as error:
        raise RedisRespError(
            f"Redis connect to {config.endpoint.host}:{config.endpoint.port} failed: {error}"
        ) from error
    result = _PooledSocket(reader=reader, writer=writer)
    return result


async def _acquire_socket(
    *,
    config: RedisPoolConfig,
    state: _PoolState,
) -> tuple[_PooledSocket, bool]:
    """Pop a healthy idle socket or open a new authenticated TCP connection.

    Args:
        config: Immutable pool settings.
        state: Mutable pool state holding idle sockets and counters.
    Return:
        Tuple ``(socket, was_reused)`` where ``was_reused`` is True for idle-queue hits.
    """
    if not config.enabled:
        raise RedisRespError("Redis connection pool is disabled")
    if state.closed:
        raise RedisRespError("Redis connection pool is closed")

    while state.idle:
        candidate = state.idle.pop()
        if is_connection_reusable(reader=candidate.reader, writer=candidate.writer):
            state.reused_connections += 1
            return candidate, True
        await close_stream_writer(
            writer=candidate.writer,
            timeout_seconds=bounded_close_timeout(timeout_seconds=config.connect_timeout_seconds),
        )

    fresh = await _open_pooled_socket(config=config)
    state.created_connections += 1
    return fresh, False


async def _release_socket(
    *,
    config: RedisPoolConfig,
    state: _PoolState,
    socket: _PooledSocket,
    healthy: bool,
) -> None:
    """Return a clean open socket to the idle queue or close and discard it safely.

    Args:
        config: Immutable pool settings.
        state: Mutable pool state.
        socket: Checked-out pooled socket pair.
        healthy: False when the socket encountered an error, cancellation, or dirty state.
    Return:
        None.
    """
    can_reuse = (
        healthy
        and not state.closed
        and len(state.idle) < config.max_size
        and is_connection_reusable(reader=socket.reader, writer=socket.writer)
    )
    if can_reuse:
        state.idle.append(socket)
        return
    await close_stream_writer(
        writer=socket.writer,
        timeout_seconds=bounded_close_timeout(timeout_seconds=config.command_timeout_seconds),
    )


async def _discard_socket_preserving_error(
    *,
    socket: _PooledSocket,
    error: BaseException,
    timeout_seconds: float,
) -> None:
    """Discard a broken or cancelled socket while preserving the caller's original exception.

    Args:
        socket: Broken or interrupted pooled socket.
        error: Original exception or CancelledError that triggered discard.
        timeout_seconds: Bounded close timeout reference.
    Return:
        None, or re-raises ``error`` if close itself is re-cancelled.
    """
    await close_writer_after_handshake_failure(
        writer=socket.writer,
        original_error=error,
        timeout_seconds=timeout_seconds,
    )


async def _execute_pooled_pipeline(
    *,
    config: RedisPoolConfig,
    state: _PoolState,
    semaphore: asyncio.Semaphore,
    commands: Sequence[Sequence[str]],
    timeout_seconds: float | None,
) -> list[RespValue]:
    """Execute one pipelined Redis round-trip with bounded concurrency and single stale-EOF retry.

    Args:
        config: Immutable pool settings.
        state: Mutable pool state.
        semaphore: Bounded concurrency semaphore sized to ``config.max_size``.
        commands: Ordered RESP2 commands to send.
        timeout_seconds: Optional per-call timeout override in seconds.
    Return:
        List of decoded RespValue replies matching ``commands`` 1:1.
    """
    if not commands:
        return []
    effective_timeout = _resolve_timeout(
        override=timeout_seconds,
        default=config.command_timeout_seconds,
    )
    async with semaphore:
        socket, reused = await _acquire_socket(config=config, state=state)
        try:
            replies = await _write_and_read_pipeline(
                reader=socket.reader,
                writer=socket.writer,
                commands=commands,
                timeout_seconds=effective_timeout,
                detect_stale_before_reply=reused,
            )
        except _StaleIdleSocketError:
            await close_stream_writer(
                writer=socket.writer,
                timeout_seconds=bounded_close_timeout(timeout_seconds=effective_timeout),
            )
            state.stale_retries += 1
            retry_socket = await _open_pooled_socket(config=config)
            state.created_connections += 1
            try:
                replies = await _write_and_read_pipeline(
                    reader=retry_socket.reader,
                    writer=retry_socket.writer,
                    commands=commands,
                    timeout_seconds=effective_timeout,
                    detect_stale_before_reply=False,
                )
            except BaseException as retry_error:
                await _discard_socket_preserving_error(
                    socket=retry_socket,
                    error=retry_error,
                    timeout_seconds=effective_timeout,
                )
                raise
            await _release_socket(
                config=config,
                state=state,
                socket=retry_socket,
                healthy=True,
            )
            return replies
        except BaseException as error:
            await _discard_socket_preserving_error(
                socket=socket,
                error=error,
                timeout_seconds=effective_timeout,
            )
            raise

        await _release_socket(
            config=config,
            state=state,
            socket=socket,
            healthy=True,
        )
        return replies


async def _drain_idle_sockets(*, config: RedisPoolConfig, state: _PoolState) -> None:
    """Mark the pool closed and cleanly close every idle pooled TCP socket.

    Args:
        config: Immutable pool settings.
        state: Mutable pool state.
    Return:
        None.
    """
    state.closed = True
    sockets: list[_PooledSocket] = []
    while state.idle:
        sockets.append(state.idle.pop())
    close_timeout = bounded_close_timeout(timeout_seconds=config.connect_timeout_seconds)
    for pooled in sockets:
        await close_stream_writer(writer=pooled.writer, timeout_seconds=close_timeout)


class PooledRedisSession:
    """Single checked-out pooled RESP2 connection for multi-roundtrip WATCH/MULTI/EXEC sequences."""

    def __init__(
        self,
        *,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        timeout_seconds: float,
    ) -> None:
        """Bind a checked-out pooled stream pair and effective command timeout.

        Args:
            reader: Checked-out asyncio StreamReader.
            writer: Checked-out asyncio StreamWriter.
            timeout_seconds: Positive per-command timeout in seconds.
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
        """Send one or more RESP2 commands over this pinned connection in order.

        Args:
            commands: Ordered sequence of RESP2 command argument sequences.
        Return:
            List of decoded RespValue replies matching ``commands`` 1:1.
        """
        if not commands:
            empty: list[RespValue] = []
            return empty
        replies = await _write_and_read_pipeline(
            reader=self._reader,
            writer=self._writer,
            commands=commands,
            timeout_seconds=self._timeout_seconds,
            detect_stale_before_reply=False,
        )
        return replies

    async def execute_command(self, *, parts: Sequence[str]) -> RespValue:
        """Execute a single RESP2 command over this pinned connection.

        Args:
            parts: Command verb followed by UTF-8 string arguments.
        Return:
            Decoded RespValue reply.
        """
        replies = await self.execute_pipeline(commands=(parts,))
        result = replies[0] if replies else None
        return result


class RedisConnectionPool:
    """Lifespan-owned bounded async TCP socket pool for redis:// RESP2 endpoints."""

    def __init__(
        self,
        *,
        redis_url: str,
        max_size: int = int(RedisPoolBudgetEnum.DEFAULT_MAX_SIZE),
        connect_timeout_seconds: float = _DEFAULT_CONNECT_TIMEOUT_SECONDS,
        command_timeout_seconds: float = _DEFAULT_COMMAND_TIMEOUT_SECONDS,
        key_prefix: str = str(RedisKeyPrefixEnum.PRODUCTION_ROOT),
        enabled: bool = True,
    ) -> None:
        """Initialize a bounded async RESP2 socket pool for one Redis endpoint.

        Args:
            redis_url: Validated redis:// endpoint URL string.
            max_size: Maximum concurrent sockets permitted by the pool semaphore.
            connect_timeout_seconds: Connect/AUTH/SELECT handshake timeout in seconds.
            command_timeout_seconds: Default per-command drain/read timeout in seconds.
            key_prefix: Namespace prefix applied by high-level stores for key isolation.
            enabled: When False, fails fast without opening TCP sockets (for unit-test isolation).
        Return:
            None.
        """
        self.config = _build_pool_config(
            redis_url=redis_url,
            max_size=max_size,
            connect_timeout_seconds=connect_timeout_seconds,
            command_timeout_seconds=command_timeout_seconds,
            key_prefix=key_prefix,
            enabled=enabled,
        )
        self._semaphore = asyncio.Semaphore(self.config.max_size)
        self._state = _PoolState(
            idle=deque(),
            closed=False,
            created_connections=0,
            reused_connections=0,
            stale_retries=0,
        )

    def format_key(self, *, key: str) -> str:
        """Apply this pool's configured namespace prefix to a logical Redis key.

        Args:
            key: Non-empty logical key string without NUL bytes.
        Return:
            Fully qualified Redis key prefixed with ``self.config.key_prefix``.
        """
        result = _format_prefixed_key(key_prefix=self.config.key_prefix, key=key)
        return result

    async def execute_pipeline(
        self,
        *,
        commands: Sequence[Sequence[str]],
        timeout_seconds: float | None = None,
    ) -> list[RespValue]:
        """Execute one pipelined RESP2 command batch using a pooled connection.

        Args:
            commands: Ordered sequence of RESP2 command argument sequences.
            timeout_seconds: Optional positive per-call timeout override in seconds.
        Return:
            List of decoded RespValue replies matching ``commands`` 1:1.
        """
        replies = await _execute_pooled_pipeline(
            config=self.config,
            state=self._state,
            semaphore=self._semaphore,
            commands=commands,
            timeout_seconds=timeout_seconds,
        )
        return replies

    async def execute_command(
        self,
        *,
        parts: Sequence[str],
        timeout_seconds: float | None = None,
    ) -> RespValue:
        """Execute a single RESP2 command using a pooled connection.

        Args:
            parts: Command verb followed by string arguments.
            timeout_seconds: Optional positive per-call timeout override in seconds.
        Return:
            Decoded RespValue reply.
        """
        replies = await self.execute_pipeline(
            commands=(parts,),
            timeout_seconds=timeout_seconds,
        )
        result = replies[0] if replies else None
        return result

    @asynccontextmanager
    async def checkout_session(
        self,
        *,
        timeout_seconds: float | None = None,
    ) -> AsyncGenerator[PooledRedisSession]:
        """Check out a pinned pooled session for multi-roundtrip transactions like WATCH/MULTI/EXEC.

        Args:
            timeout_seconds: Optional positive per-call timeout override in seconds.
        Return:
            Async context manager yielding a PooledRedisSession and returning or discarding it.
        """
        effective_timeout = _resolve_timeout(
            override=timeout_seconds,
            default=self.config.command_timeout_seconds,
        )
        async with self._semaphore:
            socket, _reused = await _acquire_socket(config=self.config, state=self._state)
            session = PooledRedisSession(
                reader=socket.reader,
                writer=socket.writer,
                timeout_seconds=effective_timeout,
            )
            try:
                yield session
            except BaseException as error:
                await _discard_socket_preserving_error(
                    socket=socket,
                    error=error,
                    timeout_seconds=effective_timeout,
                )
                raise
            await _release_socket(
                config=self.config,
                state=self._state,
                socket=socket,
                healthy=True,
            )

    def snapshot_metrics(self) -> RedisPoolMetrics:
        """Capture an immutable point-in-time snapshot of pool connection counters.

        Args:
            None.
        Return:
            RedisPoolMetrics summarizing idle, created, reused, and stale-retry counts.
        """
        metrics = RedisPoolMetrics(
            idle_connections=len(self._state.idle),
            created_connections=self._state.created_connections,
            reused_connections=self._state.reused_connections,
            stale_retries=self._state.stale_retries,
            closed=self._state.closed,
        )
        return metrics

    async def aclose(self) -> None:
        """Idempotently close the pool and shut down all idle TCP sockets cleanly.

        Args:
            None.
        Return:
            None.
        """
        await _drain_idle_sockets(config=self.config, state=self._state)
