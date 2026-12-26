"""Contract tests for shared async RESP2 pool, single-flight, GETDEL, rate limiting, and isolation."""

import asyncio
import time

import httpx
import pytest

from app.console.application.notifications import console_notification_relay
from app.console.application.notifications.console_notification_relay import (
    _iter_notification_pubsub_sse,
)
from app.console.utils.notification_key_utils import local_notification_recipient_id
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.redis.redis_coordination import RedisCoordinationStore, RedisRateLimitDecision
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.redis.resp_wire import RedisRespError
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.resp_test_server import running_resp_server as _running_server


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
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            assert server.accepted_connections == 1
            assert pool._state.created_connections == 1
            assert pool._state.reused_connections == 2
            assert len(pool._state.idle) == 1

            # Bounded concurrency: 6 concurrent slow commands on max_size=2 never exceed 2 sockets.
            server.command_delay_seconds = 0.03
            replies = await asyncio.gather(
                *(pool.execute_command(parts=("PING",), timeout_seconds=None) for _ in range(6))
            )
            server.command_delay_seconds = 0.0
            assert replies == ["PONG"] * 6
            assert server.max_concurrent_connections <= 2
            assert server.accepted_connections <= 2

            # Case A: Server closes all idle sockets before next checkout (detectable via at_eof).
            server.close_all_clients()
            await asyncio.sleep(0.02)
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"

            # Case B: Idle socket dies right as next command is written (pre-reply EOF -> 1 retry).
            pre_retry_created = pool._state.created_connections
            server.drop_next_reused_before_reply = True
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            assert pool._state.stale_retries == 1
            assert pool._state.created_connections == pre_retry_created + 1

            # Case C: Mid-frame partial EOF must NOT blindly retry; must fail & discard broken socket.
            server.drop_next_partial_reply = True
            with pytest.raises(RedisRespError):
                await pool.execute_command(parts=("PING",), timeout_seconds=None)
            assert pool._state.stale_retries == 1
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"

            # Case D: Cancelled command mid-flight discards socket cleanly without leaking tasks.
            release_stall = asyncio.Event()
            reached_stall = asyncio.Event()
            server.stall_command_event = release_stall
            server.stall_reached_event = reached_stall
            baseline = set(asyncio.all_tasks())
            stalled_task = asyncio.create_task(
                pool.execute_command(parts=("PING",), timeout_seconds=None)
            )
            await asyncio.wait_for(reached_stall.wait(), timeout=2.0)
            stalled_task.cancel("abort-redis-cmd")
            with pytest.raises(asyncio.CancelledError):
                await stalled_task
            server.stall_command_event = None
            server.stall_reached_event = None
            release_stall.set()
            await asyncio.sleep(0.02)
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            leaked = [t for t in asyncio.all_tasks() if t not in baseline and t is not stalled_task]
            # Exclude in-process server handler tasks for currently idle pooled socket(s).
            assert len(leaked) <= len(pool._state.idle)
        finally:
            await pool.aclose()

        # Idempotent aclose rejects subsequent work cleanly.
        await pool.aclose()
        assert pool._state.closed is True
        assert len(pool._state.idle) == 0
        with pytest.raises(RedisRespError, match="closed"):
            await pool.execute_command(parts=("PING",), timeout_seconds=None)


@pytest.mark.asyncio
async def test_reply_timeout_on_reused_socket_sends_the_command_once() -> None:
    """A slow reply is not a stale socket: resending could run INCR or GETDEL twice."""
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            max_size=1,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
            key_prefix="unit:",
        )
        try:
            assert await pool.execute_command(parts=("PING",), timeout_seconds=None) == "PONG"
            server.command_delay_seconds = 0.2
            with pytest.raises(RedisRespError):
                await pool.execute_command(parts=("INCR", "hits"), timeout_seconds=0.05)
            server.command_delay_seconds = 0.0
            assert pool._state.reused_connections == 1
            assert server.command_log.count(("INCR", "hits")) == 1
        finally:
            await pool.aclose()


@pytest.mark.asyncio
async def test_notification_keepalive_revision_polls_reuse_pooled_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SSE keepalive GET revision_key ticks reuse one pooled socket instead of opening per tick."""
    monkeypatch.setattr(console_notification_relay, "_KEEPALIVE_SECONDS", 0.03)
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            max_size=2,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
            key_prefix="test:",
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(404)),
            base_url="http://127.0.0.1:8798",
        ) as http_client:
            calling = OrchestrationCalling(
                client=http_client,
                base_url="http://127.0.0.1:8798",
                authorization=None,
                trace=None,
                session_id=None,
            )
            try:
                stream = _iter_notification_pubsub_sse(
                    orchestration_calling=calling,
                    redis_pool=pool,
                    recipient_id=local_notification_recipient_id(),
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

                assert pool._state.created_connections == 1
                assert pool._state.reused_connections >= 2
                rev_gets = [
                    cmd for cmd in server.command_log if cmd[0] == "GET" and "rev" in cmd[1]
                ]
                assert len(rev_gets) >= 3
            finally:
                await pool.aclose()


@pytest.mark.asyncio
async def test_cache_store_ttl_validation_and_singleflight_coalescing_contracts() -> None:
    """Verify positive-TTL rejection, single-flight coalescing, should_cache, lock CAS, and fail-open."""
    async with _running_server() as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            key_prefix="sf:",
            max_size=4,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
        )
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
                        wait_budget_ms=1_500,
                        should_cache=None,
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
                    wait_budget_ms=2_000,
                ),
                store.fetch_or_compute_singleflight(
                    key="no-cache",
                    ttl_seconds=60,
                    compute=_compute_uncached,
                    should_cache=lambda _val: False,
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
                should_cache=None,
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
                    wait_budget_ms=1_000,
                    should_cache=None,
                )
            )
            await asyncio.wait_for(leader_ready.wait(), timeout=2.0)
            follower_task = asyncio.create_task(
                store.fetch_or_compute_singleflight(
                    key="flaky",
                    ttl_seconds=30,
                    compute=_fail_then_succeed,
                    wait_budget_ms=1_000,
                    should_cache=None,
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
        max_size=4,
        key_prefix="test:",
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
                should_cache=None,
            )
            == "computed-offline"
        )
    finally:
        await offline_pool.aclose()


@pytest.mark.asyncio
async def test_ephemeral_secret_getdel_race_fallback_and_rate_limit_window() -> None:
    """Verify atomic single-use GETDEL race, MULTI/GET/DEL fallback, and NX rate-limit windows."""
    # Part A: Native GETDEL concurrent race + fixed-window rate limiter.
    async with _running_server(support_getdel=True) as (redis_url, server):
        pool = RedisConnectionPool(
            redis_url=redis_url,
            key_prefix="coord:",
            max_size=4,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
        )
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
        pool = RedisConnectionPool(
            redis_url=redis_url,
            key_prefix="fallback:",
            max_size=4,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
        )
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
async def test_default_test_app_never_reaches_the_live_redis() -> None:
    """The gateway shares this host with a live Redis that test apps must not touch."""
    assert GatewaySettingsBuilder().build_runtime().redis_url == "redis://127.0.0.1:6379/0"

    default_app = GatewayTestClientBuilder().build_app()
    async with default_app.router.lifespan_context(default_app):
        container = default_app.state.dishka_container
        pool = await container.get(RedisConnectionPool)
        cache = await container.get(RedisCacheStore)
        coord = await container.get(RedisCoordinationStore)
        assert pool.config.redis_url == "redis://127.0.0.1:1/0"
        assert pool.config.key_prefix.startswith("test:")
        assert await cache.write_str(key="leak-check", value="nope", ttl_seconds=30) is False
        assert await cache.read_str(key="leak-check") is None
        assert await coord.check_rate_limit(key="rl", limit=1, window_seconds=10) == (True, 0, 0)
        assert pool._state.created_connections == 0
