"""Contract tests for shared async RESP2 pool, single-flight, GETDEL, rate limiting, and isolation."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest

from app.console.application.notifications.console_notification_relay import (
    _iter_notification_pubsub_sse,
)
from app.shared.redis.redis_coordination import RedisCoordinationStore, RedisRateLimitDecision
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.redis.resp_wire import RedisRespError, read_resp_frame
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder


def _encode_bulk_string(value: str | None) -> bytes:
    """Encode a RESP2 bulk string or null bulk string."""
    if value is None:
        return b"$-1\r\n"
    raw = value.encode("utf-8")
    return f"${len(raw)}\r\n".encode("ascii") + raw + b"\r\n"


def _encode_array(items: list[bytes]) -> bytes:
    """Encode a RESP2 array of pre-encoded wire frames."""
    return f"*{len(items)}\r\n".encode("ascii") + b"".join(items)


@dataclass(slots=True)
class _RespTestServer:
    """Deterministic loopback RESP2 test server supporting pool, CAS, GETDEL, and fault injection."""

    kv: dict[str, str] = field(default_factory=dict)
    ttls_sec: dict[str, int] = field(default_factory=dict)
    expire_calls: list[tuple[str, int, str | None]] = field(default_factory=list)
    key_versions: dict[str, int] = field(default_factory=dict)
    command_log: list[tuple[str, ...]] = field(default_factory=list)
    active_writers: set[asyncio.StreamWriter] = field(default_factory=set)
    accepted_connections: int = 0
    active_connections: int = 0
    max_concurrent_connections: int = 0
    support_getdel: bool = True
    drop_next_reused_before_reply: bool = False
    drop_next_partial_reply: bool = False
    command_delay_seconds: float = 0.0
    stall_command_event: asyncio.Event | None = None
    stall_reached_event: asyncio.Event | None = None

    def _bump(self, key: str) -> None:
        self.key_versions[key] = self.key_versions.get(key, 0) + 1

    def close_all_clients(self) -> None:
        """Force-close all currently idle server-side sockets to simulate idle FIN/EOF."""
        for writer in list(self.active_writers):
            if not writer.is_closing():
                writer.close()

    async def _execute_one(
        self,
        args: list[str],
        writer: asyncio.StreamWriter,
    ) -> bytes:
        verb = args[0].upper()
        self.command_log.append(tuple(args))
        if self.command_delay_seconds > 0.0:
            await asyncio.sleep(self.command_delay_seconds)
        if verb == "PING":
            return b"+PONG\r\n"
        if verb == "SELECT":
            return b"+OK\r\n"
        if verb == "GET" and len(args) >= 2:
            return _encode_bulk_string(self.kv.get(args[1]))
        if verb == "SET" and len(args) >= 3:
            key, val = args[1], args[2]
            upper_opts = [opt.upper() for opt in args[3:]]
            if "NX" in upper_opts and key in self.kv:
                return b"$-1\r\n"
            self.kv[key] = val
            self._bump(key)
            for idx in range(3, len(args) - 1):
                opt = args[idx].upper()
                if opt == "EX":
                    self.ttls_sec[key] = int(args[idx + 1])
                elif opt == "PX":
                    self.ttls_sec[key] = max(1, (int(args[idx + 1]) + 999) // 1000)
            return b"+OK\r\n"
        if verb == "DEL" and len(args) >= 2:
            removed = 0
            for key in args[1:]:
                if key in self.kv:
                    del self.kv[key]
                    self.ttls_sec.pop(key, None)
                    removed += 1
                    self._bump(key)
            return f":{removed}\r\n".encode("ascii")
        if verb == "GETDEL" and len(args) >= 2:
            if not self.support_getdel:
                return b"-ERR unknown command 'GETDEL'\r\n"
            key = args[1]
            existing = self.kv.pop(key, None)
            self.ttls_sec.pop(key, None)
            if existing is not None:
                self._bump(key)
            return _encode_bulk_string(existing)
        if verb == "INCR" and len(args) >= 2:
            key = args[1]
            nxt = int(self.kv.get(key, "0")) + 1
            self.kv[key] = str(nxt)
            self._bump(key)
            return f":{nxt}\r\n".encode("ascii")
        if verb == "EXPIRE" and len(args) >= 3:
            key = args[1]
            seconds = int(args[2])
            flag = args[3].upper() if len(args) >= 4 else None
            self.expire_calls.append((key, seconds, flag))
            if key not in self.kv:
                return b":0\r\n"
            if flag == "NX" and key in self.ttls_sec:
                return b":0\r\n"
            self.ttls_sec[key] = seconds
            return b":1\r\n"
        if verb == "TTL" and len(args) >= 2:
            key = args[1]
            if key not in self.kv:
                return b":-2\r\n"
            if key not in self.ttls_sec:
                return b":-1\r\n"
            return f":{self.ttls_sec[key]}\r\n".encode("ascii")
        if verb == "ZREMRANGEBYSCORE":
            return b":0\r\n"
        if verb == "ZREVRANGE":
            return _encode_array([])
        if verb == "SUBSCRIBE" and len(args) >= 2:
            channel = args[1]
            return _encode_array(
                [
                    _encode_bulk_string("subscribe"),
                    _encode_bulk_string(channel),
                    b":1\r\n",
                ]
            )
        return f"-ERR unknown command '{verb}'\r\n".encode()

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Serve one persistent RESP2 TCP client connection with WATCH/MULTI/EXEC support."""
        self.accepted_connections += 1
        self.active_connections += 1
        self.max_concurrent_connections = max(
            self.max_concurrent_connections,
            self.active_connections,
        )
        self.active_writers.add(writer)
        commands_on_conn = 0
        watched_versions: dict[str, int] = {}
        in_multi = False
        queued: list[list[str]] = []
        try:
            while True:
                try:
                    frame = await read_resp_frame(reader=reader)
                except asyncio.IncompleteReadError, RedisRespError, ConnectionError:
                    break
                if not isinstance(frame, list) or not frame:
                    break
                args = [str(part) for part in frame]
                commands_on_conn += 1

                if self.drop_next_reused_before_reply and commands_on_conn > 1:
                    self.drop_next_reused_before_reply = False
                    break
                if self.drop_next_partial_reply:
                    self.drop_next_partial_reply = False
                    writer.write(b"$10\r\nabc")
                    await writer.drain()
                    break
                if self.stall_command_event is not None:
                    if self.stall_reached_event is not None:
                        self.stall_reached_event.set()
                    await self.stall_command_event.wait()

                verb = args[0].upper()
                if verb == "WATCH" and not in_multi:
                    for key in args[1:]:
                        watched_versions[key] = self.key_versions.get(key, 0)
                    writer.write(b"+OK\r\n")
                elif verb == "UNWATCH" and not in_multi:
                    watched_versions.clear()
                    writer.write(b"+OK\r\n")
                elif verb == "MULTI":
                    in_multi = True
                    queued = []
                    writer.write(b"+OK\r\n")
                elif verb == "DISCARD":
                    in_multi = False
                    queued = []
                    watched_versions.clear()
                    writer.write(b"+OK\r\n")
                elif verb == "EXEC":
                    in_multi = False
                    pending = queued
                    queued = []
                    dirty = any(
                        self.key_versions.get(k, 0) != v for k, v in watched_versions.items()
                    )
                    watched_versions.clear()
                    if dirty:
                        writer.write(b"*-1\r\n")
                    else:
                        exec_replies = [await self._execute_one(cmd, writer) for cmd in pending]
                        writer.write(_encode_array(exec_replies))
                elif in_multi:
                    queued.append(args)
                    writer.write(b"+QUEUED\r\n")
                else:
                    reply = await self._execute_one(args, writer)
                    writer.write(reply)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            self.active_writers.discard(writer)
            self.active_connections -= 1
            if not writer.is_closing():
                writer.close()


@asynccontextmanager
async def _running_server(
    *,
    support_getdel: bool = True,
) -> AsyncIterator[tuple[str, _RespTestServer]]:
    """Run one loopback RESP2 server on an ephemeral port and clean up on exit."""
    state = _RespTestServer(support_getdel=support_getdel)
    server = await asyncio.start_server(state.handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"redis://127.0.0.1:{port}/0", state
    finally:
        state.close_all_clients()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_pool_reuses_sockets_bounds_concurrency_and_recovers_from_stale_eof() -> None:
    """Verify socket reuse, max_size bound, stale-EOF single retry, partial-EOF failure, and aclose."""
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            max_size=2,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
            key_prefix="unit:",
        )
        try:
            assert await pool.execute_command(parts=("PING",)) == "PONG"
            assert await pool.execute_command(parts=("PING",)) == "PONG"
            assert await pool.execute_command(parts=("PING",)) == "PONG"
            assert server.accepted_connections == 1
            metrics = pool.snapshot_metrics()
            assert metrics.created_connections == 1
            assert metrics.reused_connections == 2
            assert metrics.idle_connections == 1

            # Bounded concurrency: 6 concurrent slow commands on max_size=2 never exceed 2 sockets.
            server.command_delay_seconds = 0.03
            replies = await asyncio.gather(
                *(pool.execute_command(parts=("PING",)) for _ in range(6))
            )
            server.command_delay_seconds = 0.0
            assert replies == ["PONG"] * 6
            assert server.max_concurrent_connections <= 2
            assert server.accepted_connections <= 2

            # Case A: Server closes all idle sockets before next checkout (detectable via at_eof).
            server.close_all_clients()
            await asyncio.sleep(0.02)
            assert await pool.execute_command(parts=("PING",)) == "PONG"

            # Case B: Idle socket dies right as next command is written (pre-reply EOF -> 1 retry).
            pre_retry_created = pool.snapshot_metrics().created_connections
            server.drop_next_reused_before_reply = True
            assert await pool.execute_command(parts=("PING",)) == "PONG"
            after_retry = pool.snapshot_metrics()
            assert after_retry.stale_retries == 1
            assert after_retry.created_connections == pre_retry_created + 1

            # Case C: Mid-frame partial EOF must NOT blindly retry; must fail & discard broken socket.
            server.drop_next_partial_reply = True
            with pytest.raises(RedisRespError):
                await pool.execute_command(parts=("PING",))
            assert pool.snapshot_metrics().stale_retries == 1
            assert await pool.execute_command(parts=("PING",)) == "PONG"

            # Case D: Cancelled command mid-flight discards socket cleanly without leaking tasks.
            release_stall = asyncio.Event()
            reached_stall = asyncio.Event()
            server.stall_command_event = release_stall
            server.stall_reached_event = reached_stall
            baseline = set(asyncio.all_tasks())
            stalled_task = asyncio.create_task(pool.execute_command(parts=("PING",)))
            await asyncio.wait_for(reached_stall.wait(), timeout=2.0)
            stalled_task.cancel("abort-redis-cmd")
            with pytest.raises(asyncio.CancelledError):
                await stalled_task
            server.stall_command_event = None
            server.stall_reached_event = None
            release_stall.set()
            await asyncio.sleep(0.02)
            assert await pool.execute_command(parts=("PING",)) == "PONG"
            leaked = [t for t in asyncio.all_tasks() if t not in baseline and t is not stalled_task]
            # Exclude in-process server handler tasks for currently idle pooled socket(s).
            assert len(leaked) <= pool.snapshot_metrics().idle_connections
        finally:
            await pool.aclose()

        # Idempotent aclose rejects subsequent work cleanly.
        await pool.aclose()
        assert pool.snapshot_metrics().closed is True
        assert pool.snapshot_metrics().idle_connections == 0
        with pytest.raises(RedisRespError, match="closed"):
            await pool.execute_command(parts=("PING",))


@pytest.mark.asyncio
async def test_notification_keepalive_revision_polls_reuse_pooled_connection() -> None:
    """SSE keepalive GET revision_key ticks reuse one pooled socket instead of opening per tick."""
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            max_size=2,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
        )
        try:
            stream = _iter_notification_pubsub_sse(
                redis_url=redis_url,
                poll_timeout_seconds=0.03,
                redis_pool=pool,
            )
            try:
                first_snapshot = await asyncio.wait_for(anext(stream), timeout=2.0)
                assert b'"kind":"snapshot"' in first_snapshot
                # Collect 3 keepalive ticks -> 3 GET revision_key polls over the shared pool.
                for _ in range(3):
                    tick = await asyncio.wait_for(anext(stream), timeout=2.0)
                    assert tick == b": keepalive\n\n"
            finally:
                await stream.aclose()

            metrics = pool.snapshot_metrics()
            assert metrics.created_connections == 1
            assert metrics.reused_connections >= 2
            rev_gets = [cmd for cmd in server.command_log if cmd[0] == "GET" and "rev" in cmd[1]]
            assert len(rev_gets) >= 3
        finally:
            await pool.aclose()


@pytest.mark.asyncio
async def test_cache_store_ttl_validation_and_singleflight_coalescing_contracts() -> None:
    """Verify positive-TTL rejection, single-flight coalescing, should_cache, lock CAS, and fail-open."""
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(redis_url=redis_url, key_prefix="sf:")
        store = RedisCacheStore(pool=pool)
        try:
            with pytest.raises(ValueError, match="ttl_seconds"):
                await store.write_str(key="k", value="v", ttl_seconds=0)
            with pytest.raises(ValueError, match="ttl_seconds"):
                await store.write_str(key="k", value="v", ttl_seconds=-5)

            assert await store.write_str(key="alpha", value="one", ttl_seconds=30) is True
            assert await store.read_str(key="alpha") == "one"
            assert server.ttls_sec["sf:alpha"] == 30
            assert await store.delete_keys(keys=("alpha",)) == 1
            assert await store.read_str(key="alpha") is None

            # 1. Coalescing: 5 concurrent callers trigger compute() exactly ONCE.
            compute_calls = 0
            gate = asyncio.Event()
            entered = asyncio.Event()

            async def _compute_once() -> str:
                nonlocal compute_calls
                compute_calls += 1
                entered.set()
                await gate.wait()
                return "computed-payload"

            tasks = [
                asyncio.create_task(
                    store.fetch_or_compute_singleflight(
                        key="hot",
                        ttl_seconds=60,
                        compute=_compute_once,
                        poll_interval_ms=20,
                        wait_budget_ms=1_500,
                    )
                )
                for _ in range(5)
            ]
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            await asyncio.sleep(0.05)
            gate.set()
            results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)
            assert results == ["computed-payload"] * 5
            assert compute_calls == 1
            assert server.kv["sf:hot"] == "computed-payload"
            assert server.ttls_sec["sf:hot"] == 60
            assert "sf:hot:sf_lock" not in server.kv

            # 2. should_cache=False skips Redis write and releases lock so follower computes directly.
            uncached_calls = 0

            async def _compute_uncached() -> str:
                nonlocal uncached_calls
                uncached_calls += 1
                await asyncio.sleep(0.03)
                return "transient-error-body"

            started = time.monotonic()
            uncached_results = await asyncio.gather(
                store.fetch_or_compute_singleflight(
                    key="no-cache",
                    ttl_seconds=60,
                    compute=_compute_uncached,
                    should_cache=lambda _val: False,
                    poll_interval_ms=20,
                    wait_budget_ms=2_000,
                ),
                store.fetch_or_compute_singleflight(
                    key="no-cache",
                    ttl_seconds=60,
                    compute=_compute_uncached,
                    should_cache=lambda _val: False,
                    poll_interval_ms=20,
                    wait_budget_ms=2_000,
                ),
            )
            elapsed = time.monotonic() - started
            assert uncached_results == ["transient-error-body", "transient-error-body"]
            assert uncached_calls == 2
            assert "sf:no-cache" not in server.kv
            assert elapsed < 0.8

            # 3. Safe lock release: slow winner MUST NOT delete a newer owner's lock!
            lock_key = "sf:slow:sf_lock"

            async def _slow_compute() -> str:
                assert lock_key in server.kv
                # Simulate lock expiry and re-acquisition by a newer worker.
                server.kv[lock_key] = "newer-owner-token"
                server._bump(lock_key)
                return "slow-result"

            slow_out = await store.fetch_or_compute_singleflight(
                key="slow",
                ttl_seconds=30,
                compute=_slow_compute,
            )
            assert slow_out == "slow-result"
            assert server.kv[lock_key] == "newer-owner-token"

            # 4. Leader failure releases lock and concurrent follower falls back to computing.
            attempt = 0
            leader_ready = asyncio.Event()
            release_fail = asyncio.Event()

            async def _fail_then_succeed() -> str:
                nonlocal attempt
                attempt += 1
                my_attempt = attempt
                if my_attempt == 1:
                    leader_ready.set()
                    await release_fail.wait()
                    raise RuntimeError("upstream-502")
                return "follower-recovered"

            leader_task = asyncio.create_task(
                store.fetch_or_compute_singleflight(
                    key="flaky",
                    ttl_seconds=30,
                    compute=_fail_then_succeed,
                    poll_interval_ms=20,
                    wait_budget_ms=1_000,
                )
            )
            await asyncio.wait_for(leader_ready.wait(), timeout=2.0)
            follower_task = asyncio.create_task(
                store.fetch_or_compute_singleflight(
                    key="flaky",
                    ttl_seconds=30,
                    compute=_fail_then_succeed,
                    poll_interval_ms=20,
                    wait_budget_ms=1_000,
                )
            )
            await asyncio.sleep(0.03)
            release_fail.set()
            with pytest.raises(RuntimeError, match="upstream-502"):
                await leader_task
            assert await asyncio.wait_for(follower_task, timeout=2.0) == "follower-recovered"
        finally:
            await pool.aclose()

    # 5. Fail-open when Redis is unreachable.
    offline_pool = RedisConnectionPool(
        redis_url="redis://127.0.0.1:1/0",
        connect_timeout_seconds=0.2,
        command_timeout_seconds=0.2,
    )
    offline_store = RedisCacheStore(pool=offline_pool)
    try:

        async def _offline_compute() -> str:
            return "computed-offline"

        assert await offline_store.read_str(key="x") is None
        assert await offline_store.write_str(key="x", value="y", ttl_seconds=10) is False
        assert (
            await offline_store.fetch_or_compute_singleflight(
                key="x",
                ttl_seconds=10,
                compute=_offline_compute,
            )
            == "computed-offline"
        )
        with pytest.raises(RedisRespError):
            await offline_store.read_str(key="x", fail_open=False)
    finally:
        await offline_pool.aclose()


@pytest.mark.asyncio
async def test_ephemeral_secret_getdel_race_fallback_and_rate_limit_window() -> None:
    """Verify atomic single-use GETDEL race, MULTI/GET/DEL fallback, and NX rate-limit windows."""
    # Part A: Native GETDEL concurrent race + fixed-window rate limiter.
    async with _running_server(support_getdel=True) as (redis_url, server):
        pool = RedisConnectionPool(redis_url=redis_url, key_prefix="coord:")
        coord = RedisCoordinationStore(pool=pool)
        try:
            with pytest.raises(ValueError, match="ttl_seconds"):
                await coord.store_ephemeral_secret(key="tok", value="v", ttl_seconds=0)
            with pytest.raises(ValueError, match="limit"):
                await coord.check_rate_limit(key="ip:1", limit=0, window_seconds=60)
            with pytest.raises(ValueError, match="window_seconds"):
                await coord.check_rate_limit(key="ip:1", limit=5, window_seconds=0)

            assert (
                await coord.store_ephemeral_secret(
                    key="oauth:state:1",
                    value="pkce-verifier-xyz",
                    ttl_seconds=120,
                )
                is True
            )
            assert server.ttls_sec["coord:ephemeral:oauth:state:1"] == 120

            race_results = await asyncio.gather(
                *(coord.consume_once_getdel(key="oauth:state:1") for _ in range(8))
            )
            winners = [val for val in race_results if val is not None]
            assert winners == ["pkce-verifier-xyz"]
            assert race_results.count(None) == 7
            assert await coord.consume_once_getdel(key="oauth:state:1") is None

            # Fixed-window rate limiter with EXPIRE ... NX preserving existing window TTL.
            d1 = await coord.check_rate_limit(key="client:a", limit=2, window_seconds=60)
            allowed_1, count_1, retry_1 = d1
            assert d1 == RedisRateLimitDecision(
                allowed=True,
                current_count=1,
                retry_after_seconds=0,
            )
            assert (allowed_1, count_1, retry_1) == (True, 1, 0)

            # Simulate elapsed window (TTL ticked down from 60 to 42); EXPIRE NX must NOT reset it.
            server.ttls_sec["coord:ratelimit:client:a"] = 42
            d2 = await coord.check_rate_limit(key="client:a", limit=2, window_seconds=60)
            assert d2 == RedisRateLimitDecision(
                allowed=True,
                current_count=2,
                retry_after_seconds=0,
            )
            assert server.ttls_sec["coord:ratelimit:client:a"] == 42

            d3 = await coord.check_rate_limit(key="client:a", limit=2, window_seconds=60)
            assert d3 == RedisRateLimitDecision(
                allowed=False,
                current_count=3,
                retry_after_seconds=42,
            )
            assert all(flag == "NX" for _k, _s, flag in server.expire_calls)
        finally:
            await pool.aclose()

    # Part B: Fallback MULTI/GET/DEL/EXEC when server does not implement GETDEL.
    async with _running_server(support_getdel=False) as (redis_url, _server):
        pool = RedisConnectionPool(redis_url=redis_url, key_prefix="fallback:")
        coord = RedisCoordinationStore(pool=pool)
        try:
            assert (
                await coord.store_ephemeral_secret(
                    key="oauth:legacy",
                    value="once-only",
                    ttl_seconds=60,
                )
                is True
            )
            race = await asyncio.gather(
                *(coord.consume_once_getdel(key="oauth:legacy") for _ in range(4))
            )
            assert [val for val in race if val is not None] == ["once-only"]
            assert race.count(None) == 3
        finally:
            await pool.aclose()


@pytest.mark.asyncio
async def test_gateway_test_builder_isolates_redis_pool_and_preserves_settings_default() -> None:
    """Default GatewayTestClientBuilder never touches live Redis; explicit builders isolate keys."""
    assert GatewaySettingsBuilder().build_runtime().redis_url == "redis://127.0.0.1:6379/0"

    default_app = GatewayTestClientBuilder().build_app()
    async with default_app.router.lifespan_context(default_app):
        container = default_app.state.dishka_container
        pool = await container.get(RedisConnectionPool)
        cache = await container.get(RedisCacheStore)
        coord = await container.get(RedisCoordinationStore)
        assert pool.config.enabled is False
        assert pool.config.key_prefix.startswith("test:")
        assert await cache.write_str(key="leak-check", value="nope", ttl_seconds=30) is False
        assert await cache.read_str(key="leak-check") is None
        assert await coord.check_rate_limit(key="rl", limit=1, window_seconds=10) == (True, 0, 0)
        assert pool.snapshot_metrics().created_connections == 0

    async with _running_server() as (redis_url, server):
        app_a = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        app_b = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        async with (
            app_a.router.lifespan_context(app_a),
            app_b.router.lifespan_context(app_b),
        ):
            pool_a = await app_a.state.dishka_container.get(RedisConnectionPool)
            pool_b = await app_b.state.dishka_container.get(RedisConnectionPool)
            cache_a = await app_a.state.dishka_container.get(RedisCacheStore)
            cache_b = await app_b.state.dishka_container.get(RedisCacheStore)

            assert pool_a.config.enabled is True
            assert pool_b.config.enabled is True
            assert pool_a.config.key_prefix != pool_b.config.key_prefix
            assert await cache_a.write_str(key="shared-name", value="from-a", ttl_seconds=60)
            assert await cache_a.read_str(key="shared-name") == "from-a"
            assert await cache_b.read_str(key="shared-name") is None
            assert f"{pool_a.config.key_prefix}shared-name" in server.kv
