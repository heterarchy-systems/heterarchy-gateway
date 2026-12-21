"""Contract tests for Redis CLI single-flight caching, OAuth PKCE GETDEL, and public rate limits."""

import asyncio
import base64
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import override
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI, status

from app.bootstrap import SharedProvider, create_app
from app.console.application.oauth_mcp.console_oauth_mcp_store import create_authorization_code
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_orm_base import ConsoleOrmBase
from app.console.utils.oauth_crypto_utils import sha256_hex
from app.shared.ingredient_element.gateway.console_cli_enums import CliCacheBudgetEnum
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    OAuthMcpBudgetEnum,
    OAuthRateLimitBudgetEnum,
    OAuthRedisKeyEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import RedisRespError, read_resp_frame
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.postgres_test_schema import drop_test_schema, ensure_test_schema

_LOOPBACK_HEADERS = {"host": "127.0.0.1:7979"}


def _encode_bulk_string(value: str | None) -> bytes:
    """Encode one RESP2 bulk string or null bulk string."""
    if value is None:
        return b"$-1\r\n"
    raw = value.encode("utf-8")
    return f"${len(raw)}\r\n".encode("ascii") + raw + b"\r\n"


def _encode_array(items: list[bytes]) -> bytes:
    """Encode one RESP2 array from pre-encoded wire frames."""
    return f"*{len(items)}\r\n".encode("ascii") + b"".join(items)


@dataclass(slots=True)
class _InMemoryRespServer:
    """Deterministic loopback RESP2 server supporting SET/GET/DEL/GETDEL/INCR/EXPIRE/TTL/CAS."""

    kv: dict[str, str] = field(default_factory=dict)
    ttls_sec: dict[str, int] = field(default_factory=dict)
    key_versions: dict[str, int] = field(default_factory=dict)
    command_log: list[tuple[str, ...]] = field(default_factory=list)
    active_writers: set[asyncio.StreamWriter] = field(default_factory=set)

    def _bump(self, key: str) -> None:
        self.key_versions[key] = self.key_versions.get(key, 0) + 1

    def close_all_clients(self) -> None:
        """Close every active client socket cleanly on server shutdown."""
        for writer in list(self.active_writers):
            if not writer.is_closing():
                writer.close()

    def _execute_one(self, args: list[str]) -> bytes:
        verb = args[0].upper()
        self.command_log.append(tuple(args))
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
        return f"-ERR unknown command '{verb}'\r\n".encode()

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Serve one persistent RESP2 TCP connection including WATCH/MULTI/EXEC."""
        self.active_writers.add(writer)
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
                        exec_replies = [self._execute_one(cmd) for cmd in pending]
                        writer.write(_encode_array(exec_replies))
                elif in_multi:
                    queued.append(args)
                    writer.write(b"+QUEUED\r\n")
                else:
                    writer.write(self._execute_one(args))
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            self.active_writers.discard(writer)
            if not writer.is_closing():
                writer.close()


@asynccontextmanager
async def _running_resp_server() -> AsyncIterator[tuple[str, _InMemoryRespServer]]:
    """Start one isolated loopback RESP2 server on an ephemeral port and clean up on exit."""
    state = _InMemoryRespServer()
    server = await asyncio.start_server(state.handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"redis://127.0.0.1:{port}/0", state
    finally:
        state.close_all_clients()
        server.close()
        await server.wait_closed()


class _AsyncTransportAdapter(httpx.AsyncBaseTransport):
    """Typed async httpx transport delegating to an async request handler coroutine."""

    def __init__(self, handler: Callable[[httpx.Request], asyncio.Task[httpx.Response]]) -> None:
        self._handler = handler

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._handler(request)


class _AsyncTestOverrideProvider(Provider):
    """Dishka provider overriding shared httpx.AsyncClient and RedisConnectionPool for async tests."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport,
        redis_key_prefix: str,
        redis_enabled: bool,
    ) -> None:
        super().__init__()
        self._transport = transport
        self._redis_key_prefix = redis_key_prefix
        self._redis_enabled = redis_enabled

    @provide(scope=Scope.APP)
    async def provide_console_database(
        self,
        database_settings: DatabaseSettings,
    ) -> AsyncIterator[ConsoleDatabase]:
        await ensure_test_schema(database_url=database_settings.database_url)
        database = ConsoleDatabase.from_settings(settings=database_settings)
        try:
            yield database
        finally:
            await database.dispose()
            await drop_test_schema(database_url=database_settings.database_url)

    @provide(scope=Scope.APP)
    async def provide_client(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(5.0),
        ) as client:
            yield client

    @provide(scope=Scope.APP)
    async def provide_redis_pool(
        self,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AsyncIterator[RedisConnectionPool]:
        pool = RedisConnectionPool(
            redis_url=runtime_settings.redis_url,
            connect_timeout_seconds=0.5,
            command_timeout_seconds=1.0,
            key_prefix=self._redis_key_prefix,
            enabled=self._redis_enabled,
        )
        try:
            yield pool
        finally:
            await pool.aclose()


def _configure_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate Gateway runtime state dir and provide a local operator token for Orchestration sync."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.delenv("GATEWAY_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)
    return state_dir


def _write_executable(directory: Path, name: str) -> Path:
    """Create a minimal runnable POSIX shell script for CLI path registration tests."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o755)
    return target


def _pkce_pair(verifier: str) -> tuple[str, str]:
    """Compute a valid S256 PKCE verifier/challenge pair."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _build_async_gateway_app(
    *,
    transport: httpx.AsyncBaseTransport,
    redis_url: str,
    redis_key_prefix: str,
    redis_enabled: bool,
    local_auth_fallback_dir: Path | None = None,
) -> FastAPI:
    """Assemble a real FastAPI app backed by isolated PostgreSQL, async transport, and test Redis."""
    settings = (
        GatewaySettingsBuilder()
        .with_redis_url(redis_url)
        .with_local_auth_fallback_dir(path=local_auth_fallback_dir)
        .build()
    )
    container = make_async_container(
        SharedProvider(settings),
        _AsyncTestOverrideProvider(
            transport=transport,
            redis_key_prefix=redis_key_prefix,
            redis_enabled=redis_enabled,
        ),
        FastapiProvider(),
    )
    return create_app(settings, container=container)


@pytest.mark.asyncio
async def test_cli_quotas_singleflight_coalesces_concurrent_requests_and_skips_degraded_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Degraded Runner quota errors are never cached; 2xx responses coalesce single-flight with EX 45."""
    _configure_isolated_env(tmp_path, monkeypatch)
    runner_mode = "down"
    runner_quota_calls = 0
    leader_entered = asyncio.Event()
    release_leader = asyncio.Event()

    valid_quota_payload: JsonObject = {
        "codex_state": "available",
        "primary": {
            "used_percent": 25,
            "duration_minutes": 300,
            "resets_at_sec": 1800000000,
            "nearing_exhaustion": False,
        },
        "secondary": None,
        "antigravity": {"state": "unavailable", "windows": []},
        "claude": {"state": "not_configured", "windows": []},
        "observed_at_ms": 1700000001234,
    }
    expected_gateway_quota_payload: JsonObject = {
        "codex_state": "available",
        "primary": {
            "used_percent": 25,
            "duration_minutes": 300,
            "resets_at_sec": 1800000000,
            "nearing_exhaustion": False,
        },
        "secondary": None,
        "codex_observed_at_ms": None,
        "codex_account_observed_at_ms": None,
        "codex_rate_limit": None,
        "codex_error_code": None,
        "codex_issue": None,
        "antigravity": {
            "state": "unavailable",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": None,
        },
        "claude": {
            "state": "not_configured",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": None,
        },
        "observed_at_ms": 1700000001234,
    }

    async def handle_upstream(request: httpx.Request) -> httpx.Response:
        nonlocal runner_quota_calls
        if request.method == "GET" and request.url.path == "/v1/cli/quotas":
            runner_quota_calls += 1
            if runner_mode == "down":
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "down"})
            if runner_mode == "gate":
                leader_entered.set()
                await release_leader.wait()
            return httpx.Response(status.HTTP_200_OK, json=valid_quota_payload)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async with _running_resp_server() as (redis_url, redis_server):
        prefix = "test:cli-quotas:"
        app = _build_async_gateway_app(
            transport=_AsyncTransportAdapter(lambda req: asyncio.create_task(handle_upstream(req))),
            redis_url=redis_url,
            redis_key_prefix=prefix,
            redis_enabled=True,
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:7979",
            ) as client,
        ):
            # 1) Upstream 503 degraded fallback must NOT be cached in Redis.
            degraded_1 = await client.get(
                "/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS
            )
            degraded_2 = await client.get(
                "/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS
            )
            assert degraded_1.status_code == status.HTTP_200_OK
            assert degraded_1.json()["codex_state"] == "unavailable"
            assert degraded_2.status_code == status.HTTP_200_OK
            assert runner_quota_calls == 2
            assert not [k for k in redis_server.kv if k.startswith(f"{prefix}cli:quotas:")]

            # 2) Valid 2xx (with antigravity unavailable) coalesces 5 concurrent callers into 1 probe.
            runner_mode = "gate"
            runner_quota_calls = 0
            tasks = [
                asyncio.create_task(
                    client.get("/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS)
                )
                for _ in range(5)
            ]
            await asyncio.wait_for(leader_entered.wait(), timeout=2.0)
            await asyncio.sleep(0.06)
            release_leader.set()
            responses = await asyncio.wait_for(asyncio.gather(*tasks), timeout=3.0)
            assert [res.status_code for res in responses] == [status.HTTP_200_OK] * 5
            assert [res.json() for res in responses] == [expected_gateway_quota_payload] * 5
            assert runner_quota_calls == 1

            cached_keys = [
                k
                for k in redis_server.kv
                if k.startswith(f"{prefix}cli:quotas:") and not k.endswith(":sf_lock")
            ]
            assert len(cached_keys) == 1
            assert redis_server.ttls_sec[cached_keys[0]] == int(
                CliCacheBudgetEnum.QUOTAS_TTL_SECONDS
            )

            # 3) Subsequent request hits warm Redis cache without calling Runner.
            runner_mode = "fast"
            cached_res = await client.get(
                "/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS
            )
            assert cached_res.status_code == status.HTTP_200_OK
            assert cached_res.json() == expected_gateway_quota_payload
            assert runner_quota_calls == 1


@pytest.mark.asyncio
async def test_cli_settings_caches_clean_sync_only_and_invalidates_on_path_and_runtime_updates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings cache skips failed Orchestration sync, caches clean sync EX 30, and invalidates on updates."""
    state_dir = _configure_isolated_env(tmp_path, monkeypatch)
    orch_healthy = False
    runner_put_calls = 0
    runner_settings_calls = 0
    runner_quota_calls = 0
    orchestration_put_calls = 0
    bin_v1 = _write_executable(tmp_path / "bin-v1", "codex")

    def handle_sync(request: httpx.Request) -> httpx.Response:
        nonlocal \
            runner_put_calls, \
            runner_settings_calls, \
            runner_quota_calls, \
            orchestration_put_calls
        decoded: JsonValue = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        body: JsonObject = decoded if isinstance(decoded, dict) else {}
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            runner_put_calls += 1
            return httpx.Response(status.HTTP_200_OK, json=body)
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            runner_settings_calls += 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={"tools": [], "detected_at_ms": 1700000000000 + runner_settings_calls},
            )
        if request.method == "GET" and request.url.path == "/v1/cli/quotas":
            runner_quota_calls += 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "codex_state": "available",
                    "primary": {
                        "used_percent": runner_quota_calls,
                        "duration_minutes": 60,
                        "resets_at_sec": 1800000000,
                    },
                    "secondary": None,
                    "antigravity": {"state": "not_configured", "windows": []},
                    "claude": {"state": "not_configured", "windows": []},
                    "observed_at_ms": 1700000000000 + runner_quota_calls,
                },
            )
        if request.method == "PUT" and request.url.path == "/internal/v1/cli-config":
            orchestration_put_calls += 1
            if not orch_healthy:
                return httpx.Response(
                    status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "orch down"}
                )
            return httpx.Response(status.HTTP_200_OK, json={"jsonStream": True})
        if request.method == "GET" and request.url.path == "/internal/v1/cli-config":
            if not orch_healthy:
                return httpx.Response(
                    status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "orch down"}
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "codexBinary": "codex",
                    "agyBinary": "agy",
                    "claudeBinary": "claude",
                    "jsonStream": True,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async with _running_resp_server() as (redis_url, redis_server):
        prefix = "test:cli-settings:"
        app = (
            GatewayTestClientBuilder()
            .with_redis_url(redis_url)
            .with_redis_key_prefix(prefix)
            .with_local_auth_fallback_dir(path=state_dir)
            .with_handler(handle_sync)
            .with_runner_config_handler(handle_sync)
            .build_app()
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:7979",
            ) as client,
        ):
            # 1) Orchestration 503 must NOT cache CliSettingsResponse or issue redundant PUTs.
            unsynced_1 = await client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            unsynced_2 = await client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            assert unsynced_1.status_code == status.HTTP_200_OK
            assert unsynced_2.status_code == status.HTTP_200_OK
            assert runner_settings_calls == 2
            assert runner_put_calls == 0
            assert orchestration_put_calls == 0
            assert not [k for k in redis_server.kv if k.startswith(f"{prefix}cli:settings:")]

            # 2) Once Orchestration matches cleanly, response is cached EX 30 with 0 redundant PUTs.
            orch_healthy = True
            clean_1 = await client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            clean_2 = await client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            assert clean_1.status_code == status.HTTP_200_OK
            assert clean_2.json() == clean_1.json()
            assert runner_settings_calls == 3
            assert runner_put_calls == 0
            assert orchestration_put_calls == 0
            settings_keys = [
                k
                for k in redis_server.kv
                if k.startswith(f"{prefix}cli:settings:") and not k.endswith(":sf_lock")
            ]
            assert len(settings_keys) == 1
            assert redis_server.ttls_sec[settings_keys[0]] == int(
                CliCacheBudgetEnum.SETTINGS_TTL_SECONDS
            )

            # Warm quotas cache under generation "0".
            q1 = await client.get("/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS)
            assert q1.status_code == status.HTTP_200_OK
            assert runner_quota_calls == 1

            # 3) POST /cli/path pushes Runner+Orch config and bumps cli:cache_gen immediately.
            updated = await client.post(
                "/diagnostics/console/cli/path",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "codex", "path": str(bin_v1)},
            )
            assert updated.status_code == status.HTTP_200_OK
            assert runner_settings_calls == 4
            assert runner_put_calls == 1
            assert orchestration_put_calls == 1
            assert f"{prefix}cli:cache_gen" in redis_server.kv

            # Clearing path back to original empty config MUST still miss earlier cached "0" entry!
            cleared = await client.post(
                "/diagnostics/console/cli/path",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "codex", "path": ""},
            )
            assert cleared.status_code == status.HTTP_200_OK
            assert runner_settings_calls == 5
            assert runner_put_calls == 2
            assert orchestration_put_calls == 2

            # Quotas read after path mutation misses the earlier generation cache.
            q2 = await client.get("/diagnostics/console/cli/quotas", headers=_LOOPBACK_HEADERS)
            assert q2.status_code == status.HTTP_200_OK
            assert runner_quota_calls == 2

            # 4) PUT /runtime-settings bumps cli:cache_gen so next GET /cli reconciles drift.
            gen_before_runtime = redis_server.kv[f"{prefix}cli:cache_gen"]
            rt_update = await client.put(
                "/diagnostics/console/runtime-settings",
                headers=_LOOPBACK_HEADERS,
                json={"public_domain": None, "excluded_build_root": "/Volumes/TestSSD/Build"},
            )
            assert rt_update.status_code == status.HTTP_200_OK
            assert redis_server.kv[f"{prefix}cli:cache_gen"] != gen_before_runtime
            assert runner_put_calls == 3
            assert orchestration_put_calls == 3

            after_rt = await client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            assert after_rt.status_code == status.HTTP_200_OK
            assert runner_settings_calls == 6
            assert runner_put_calls == 4
            assert orchestration_put_calls == 4

            # Cached follow-up probe hits Redis with zero additional Runner or Orchestration PUTs.
            after_rt_cached = await client.get(
                "/diagnostics/console/cli", headers=_LOOPBACK_HEADERS
            )
            assert after_rt_cached.status_code == status.HTTP_200_OK
            assert runner_settings_calls == 6
            assert runner_put_calls == 4
            assert orchestration_put_calls == 4


@pytest.mark.asyncio
async def test_oauth_pkce_redis_getdel_single_winner_race_zero_sql_growth_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Active Redis stores PKCE codes EX 600 with 0 SQL rows, strict single-winner GETDEL, and 503 fail-closed."""
    _configure_isolated_env(tmp_path, monkeypatch)
    redirect_uri = "https://claude.ai/api/mcp/auth_callback"

    async with _running_resp_server() as (redis_url, redis_server):
        prefix = "test:oauth-pkce:"
        app = (
            GatewayTestClientBuilder()
            .with_redis_url(redis_url)
            .with_redis_key_prefix(prefix)
            .build_app()
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            reg = await client.post(
                "/oauth/register",
                json={"client_name": "RaceClient", "redirect_uris": [redirect_uri]},
            )
            assert reg.status_code == status.HTTP_201_CREATED
            client_id = str(reg.json()["client_id"])

            # 1) Mint code -> stored in Redis with EX 600 and ZERO rows in SQL oauth_codes.
            verifier, challenge = _pkce_pair("race-verifier-0123456789-abcdefghijklmnopqrstuvwxyz")
            auth = await client.get(
                "/oauth/authorize",
                params={
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "state": "s1",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
                follow_redirects=False,
            )
            assert auth.status_code == status.HTTP_302_FOUND
            code = parse_qs(urlsplit(auth.headers["location"]).query)["code"][0]
            expected_redis_key = f"{prefix}ephemeral:{OAuthRedisKeyEnum.PKCE_CODE_PREFIX.value}{sha256_hex(value=code)}"
            assert expected_redis_key in redis_server.kv
            assert redis_server.ttls_sec[expected_redis_key] == int(
                OAuthMcpBudgetEnum.AUTH_CODE_TTL_SECONDS
            )

            assert "oauth_codes" not in ConsoleOrmBase.metadata.tables

            # 2) Concurrent redemption race: 8 parallel POST /oauth/token -> EXACTLY 1 winner!
            race_responses = await asyncio.gather(
                *(
                    client.post(
                        "/oauth/token",
                        data={
                            "grant_type": "authorization_code",
                            "code": code,
                            "redirect_uri": redirect_uri,
                            "client_id": client_id,
                            "code_verifier": verifier,
                        },
                    )
                    for _ in range(8)
                )
            )
            winners = [res for res in race_responses if res.status_code == status.HTTP_200_OK]
            losers = [
                res for res in race_responses if res.status_code == status.HTTP_400_BAD_REQUEST
            ]
            assert len(winners) == 1
            assert len(losers) == 7
            assert all(res.json()["error"] == "invalid_grant" for res in losers)
            assert expected_redis_key not in redis_server.kv
            assert any(cmd[0].upper() == "GETDEL" for cmd in redis_server.command_log)

            # 3) RFC 6749 §4.1.2: bad code_verifier burns the code so retry with valid verifier fails.
            verifier_2, challenge_2 = _pkce_pair(
                "burn-verifier-0123456789-abcdefghijklmnopqrstuvwxyz"
            )
            auth_2 = await client.get(
                "/oauth/authorize",
                params={
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "code_challenge": challenge_2,
                    "code_challenge_method": "S256",
                },
                follow_redirects=False,
            )
            code_2 = parse_qs(urlsplit(auth_2.headers["location"]).query)["code"][0]
            bad_attempt = await client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code_2,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "code_verifier": "wrong-verifier",
                },
            )
            assert bad_attempt.status_code == status.HTTP_400_BAD_REQUEST
            assert bad_attempt.json()["error"] == "invalid_grant"

            retry_valid = await client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code_2,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "code_verifier": verifier_2,
                },
            )
            assert retry_valid.status_code == status.HTTP_400_BAD_REQUEST
            assert retry_valid.json()["error"] == "invalid_grant"

    # 4) Fail-closed when active Redis endpoint is unreachable (fail_open=False -> HTTP 503).
    offline_app = GatewayTestClientBuilder().with_redis_url("redis://127.0.0.1:1/0").build_app()
    async with (
        offline_app.router.lifespan_context(offline_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=offline_app),
            base_url="http://testserver",
        ) as offline_client,
    ):
        auth_fail = await offline_client.get("/oauth/authorize")
        assert auth_fail.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

        token_fail = await offline_client.post(
            "/oauth/token",
            data={"grant_type": "authorization_code", "code": "any-code"},
        )
        assert token_fail.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


@pytest.mark.asyncio
async def test_oauth_pkce_requires_active_redis_and_fails_closed_without_sql_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabled or missing Redis coordination fails closed with 503 and never writes SQL PKCE rows."""
    _configure_isolated_env(tmp_path, monkeypatch)
    redirect_uri = "http://127.0.0.1:33419/callback"
    with pytest.raises(RedisRespError):
        await create_authorization_code(
            client_id="client-no-redis",
            redirect_uri=redirect_uri,
            scope="mcp:read",
            code_challenge="",
            code_challenge_method="S256",
            coordination_store=None,
        )

    app = GatewayTestClientBuilder().build_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        reg = await client.post(
            "/oauth/register",
            json={
                "client_name": "DisabledRedisClient",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "client_credentials"],
                "token_endpoint_auth_method": "client_secret_post",
            },
        )
        assert reg.status_code == status.HTTP_201_CREATED
        reg_body = reg.json()

        auth_res = await client.get(
            "/oauth/authorize",
            params={
                "client_id": reg_body["client_id"],
                "redirect_uri": redirect_uri,
                "response_type": "code",
            },
            follow_redirects=False,
        )
        assert auth_res.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

        token_res = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": "nonexistent-code",
                "redirect_uri": redirect_uri,
                "client_id": reg_body["client_id"],
                "client_secret": reg_body["client_secret"],
            },
        )
        assert token_res.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

        cc_res = await client.post(
            "/oauth/token",
            json={
                "grant_type": "client_credentials",
                "client_id": reg_body["client_id"],
                "client_secret": reg_body["client_secret"],
            },
        )
        assert cc_res.status_code == status.HTTP_200_OK
        assert cc_res.json()["access_token"]


@pytest.mark.asyncio
async def test_public_oauth_and_mcp_rate_limits_return_429_retry_after_and_partition_subjects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/oauth/register, /oauth/token, and /mcp enforce 429 + Retry-After, isolate subjects, and fail open."""
    _configure_isolated_env(tmp_path, monkeypatch)

    async with _running_resp_server() as (redis_url, redis_server):
        prefix = "test:ratelimit:"
        app = (
            GatewayTestClientBuilder()
            .with_redis_url(redis_url)
            .with_redis_key_prefix(prefix)
            .build_app()
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # OpenAPI advertises 429 on public OAuth/MCP routes.
            openapi = (await client.get("/openapi.json")).json()
            for path in ("/oauth/register", "/oauth/token", "/mcp"):
                assert "429" in openapi["paths"][path]["post"]["responses"]

            # 1) /oauth/register: 20 req / 60s per client IP.
            ip_a_headers = {"x-forwarded-for": "203.0.113.10"}
            ip_b_headers = {"x-forwarded-for": "203.0.113.11"}
            for idx in range(int(OAuthRateLimitBudgetEnum.REGISTER_LIMIT)):
                ok = await client.post(
                    "/oauth/register",
                    headers=ip_a_headers,
                    json={"client_name": f"Client-{idx}"},
                )
                assert ok.status_code == status.HTTP_201_CREATED
            blocked_reg = await client.post(
                "/oauth/register",
                headers=ip_a_headers,
                json={"client_name": "Client-Over"},
            )
            assert blocked_reg.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            retry_reg = int(blocked_reg.headers["retry-after"])
            assert 1 <= retry_reg <= int(OAuthRateLimitBudgetEnum.WINDOW_SECONDS)

            # Distinct IP has an independent register bucket.
            other_ip_reg = await client.post(
                "/oauth/register",
                headers=ip_b_headers,
                json={"client_name": "Other-IP"},
            )
            assert other_ip_reg.status_code == status.HTTP_201_CREATED

            # 2) /oauth/token: 60 req / 60s per client IP.
            token_ip_hash = sha256_hex(value="203.0.113.20")[
                : int(OAuthRateLimitBudgetEnum.SUBJECT_DIGEST_HEX_LENGTH)
            ]
            token_rl_key = f"{prefix}ratelimit:{OAuthRedisKeyEnum.RATE_LIMIT_TOKEN_PREFIX.value}ip:{token_ip_hash}"
            redis_server.kv[token_rl_key] = str(int(OAuthRateLimitBudgetEnum.TOKEN_LIMIT) - 1)
            redis_server.ttls_sec[token_rl_key] = 37
            token_headers = {"x-forwarded-for": "203.0.113.20"}
            last_allowed = await client.post(
                "/oauth/token",
                headers=token_headers,
                data={"grant_type": "unsupported"},
            )
            assert last_allowed.status_code == status.HTTP_400_BAD_REQUEST
            blocked_token = await client.post(
                "/oauth/token",
                headers=token_headers,
                data={"grant_type": "unsupported"},
            )
            assert blocked_token.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            assert blocked_token.headers["retry-after"] == "37"

            # 3) /mcp POST: 180 req / 60s partitioned by bearer token digest (not sharing IP bucket).
            reg_resp = await client.post(
                "/oauth/register",
                headers={"x-forwarded-for": "203.0.113.30"},
                json={
                    "client_name": "McpClient",
                    "grant_types": ["client_credentials"],
                    "token_endpoint_auth_method": "client_secret_post",
                },
            )
            assert reg_resp.status_code == status.HTTP_201_CREATED
            reg_body = reg_resp.json()
            tok_a_resp = await client.post(
                "/oauth/token",
                headers={"x-forwarded-for": "203.0.113.30"},
                json={
                    "grant_type": "client_credentials",
                    "client_id": reg_body["client_id"],
                    "client_secret": reg_body["client_secret"],
                },
            )
            tok_b_resp = await client.post(
                "/oauth/token",
                headers={"x-forwarded-for": "203.0.113.30"},
                json={
                    "grant_type": "client_credentials",
                    "client_id": reg_body["client_id"],
                    "client_secret": reg_body["client_secret"],
                },
            )
            token_a = str(tok_a_resp.json()["access_token"])
            token_b = str(tok_b_resp.json()["access_token"])
            digest_len = int(OAuthRateLimitBudgetEnum.SUBJECT_DIGEST_HEX_LENGTH)
            mcp_key_a = (
                f"{prefix}ratelimit:{OAuthRedisKeyEnum.RATE_LIMIT_MCP_PREFIX.value}"
                f"bearer:{sha256_hex(value=token_a)[:digest_len]}"
            )
            redis_server.kv[mcp_key_a] = str(int(OAuthRateLimitBudgetEnum.MCP_POST_LIMIT))
            redis_server.ttls_sec[mcp_key_a] = 29

            shared_nat_ip = {"x-forwarded-for": "203.0.113.99"}
            ping_rpc: JsonObject = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            blocked_mcp_a = await client.post(
                "/mcp",
                headers={**shared_nat_ip, "authorization": f"Bearer {token_a}"},
                json=ping_rpc,
            )
            assert blocked_mcp_a.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            assert blocked_mcp_a.headers["retry-after"] == "29"

            allowed_mcp_b = await client.post(
                "/mcp",
                headers={**shared_nat_ip, "authorization": f"Bearer {token_b}"},
                json=ping_rpc,
            )
            assert allowed_mcp_b.status_code == status.HTTP_200_OK
            assert allowed_mcp_b.json()["result"] == {}

    # 4) Rate limiter fails open when Redis is unreachable (/oauth/register and /mcp still work).
    offline_app = GatewayTestClientBuilder().with_redis_url("redis://127.0.0.1:1/0").build_app()
    async with (
        offline_app.router.lifespan_context(offline_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=offline_app),
            base_url="http://testserver",
        ) as offline_client,
    ):
        reg_open = await offline_client.post(
            "/oauth/register",
            json={"client_name": "FailOpenClient"},
        )
        assert reg_open.status_code == status.HTTP_201_CREATED
        mcp_open = await offline_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": "ok", "method": "ping"},
        )
        assert mcp_open.status_code == status.HTTP_200_OK
