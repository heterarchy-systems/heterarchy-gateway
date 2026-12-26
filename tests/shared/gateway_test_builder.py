"""Typed builders and mock transport providers for Gateway HTTP route tests."""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Literal, Self
from uuid import uuid4

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.bootstrap import create_app
from app.bootstrap_providers import (
    SharedProvider,
    _forwarded_authorization,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.gateway_settings import (
    GatewayRuntimeSettings,
    GatewayServerSettings,
    GatewaySettings,
    LocalAuthConfig,
    LocalAuthDirectory,
    LocalAuthDisabled,
)
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from app.shared.types.base_types import JsonValue
from tests.shared.postgres_test_schema import (
    acquire_pooled_test_schema,
    build_test_database_url,
    default_test_redis_url,
    ensure_test_schema,
    release_pooled_test_schema,
)

type RequestHandler = Callable[[httpx.Request], httpx.Response]
type RouteResponseTable = dict[tuple[str, str], tuple[int, JsonValue]]


def runner_config_echoing_handler(handler: RequestHandler) -> RequestHandler:
    """Model a healthy Runner config PUT while forwarding other upstream requests."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            try:
                payload: JsonValue = json.loads(request.content.decode("utf-8"))
            except UnicodeDecodeError, json.JSONDecodeError:
                return httpx.Response(400, json={"code": "INVALID_SYNTHETIC_RUNNER_CONFIG"})
            if not isinstance(payload, dict):
                return httpx.Response(400, json={"code": "INVALID_SYNTHETIC_RUNNER_CONFIG"})
            return httpx.Response(200, json=payload)
        return handler(request)

    return handle


def _default_handler(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, json={"detail": "not found"})


class _MockHttpProvider(Provider):
    def __init__(
        self,
        handler: RequestHandler,
        *,
        redis_key_prefix: str,
        redis_enabled: bool,
        owns_database_schema: bool,
    ) -> None:
        super().__init__()
        self._handler = handler
        self._redis_key_prefix = redis_key_prefix
        self._redis_enabled = redis_enabled
        self._owns_database_schema = owns_database_schema

    @provide(scope=Scope.APP)
    async def provide_console_database(
        self,
        database_settings: DatabaseSettings,
    ) -> AsyncIterator[ConsoleDatabase]:
        """Provide a PostgreSQL ConsoleDatabase isolated inside an ephemeral test schema."""
        if self._owns_database_schema:
            pooled_url = await acquire_pooled_test_schema(base_url=database_settings.database_url)
            active_settings = DatabaseSettings(
                _env_file=None,
                database_url=pooled_url,
                database_pool_size=database_settings.database_pool_size,
                database_max_overflow=database_settings.database_max_overflow,
                database_pool_timeout_seconds=database_settings.database_pool_timeout_seconds,
                database_echo=database_settings.database_echo,
            )
            database = ConsoleDatabase.from_settings(settings=active_settings)
            try:
                yield database
            finally:
                await database.dispose()
                await release_pooled_test_schema(database_url=pooled_url)
            return

        await ensure_test_schema(database_url=database_settings.database_url)
        database = ConsoleDatabase.from_settings(settings=database_settings)
        try:
            yield database
        finally:
            await database.dispose()

    @provide(scope=Scope.APP)
    async def provide_redis_pool(
        self,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AsyncIterator[RedisConnectionPool]:
        """Provide an isolated RedisConnectionPool preventing live-Redis test leakage.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying the configured redis_url.
        Return:
            Async iterator yielding and cleanly closing the isolated RedisConnectionPool.
        """
        pool = RedisConnectionPool(
            redis_url=runtime_settings.redis_url,
            key_prefix=self._redis_key_prefix,
            enabled=self._redis_enabled,
        )
        try:
            yield pool
        finally:
            await pool.aclose()

    @provide(scope=Scope.APP)
    async def provide_client(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handler),
            timeout=httpx.Timeout(5.0),
        ) as client:
            yield client

    @provide(scope=Scope.REQUEST)
    async def provide_orchestration_event_calling(
        self,
        orchestration_settings: OrchestrationSettings,
        runtime_settings: GatewayRuntimeSettings,
        request: Request,
    ) -> AsyncIterator[OrchestrationEventCalling]:
        """Bind the common mock transport to an isolated event client.

        Args:
            orchestration_settings: Source origin selected by the test builder.
            runtime_settings: Shared test timeout settings.
            request: The current request's isolated backend credential.
        Return:
            Mock-backed event caller with the normal request-owned cleanup.
        """
        caller = OrchestrationEventCalling(
            base_url=orchestration_settings.orchestration_base_url,
            authorization=_forwarded_authorization(
                request=request,
                mixed_header_name="x-orchestration-authorization",
                local_auth=runtime_settings.local_auth,
            ),
            timeout_seconds=runtime_settings.http_timeout_seconds,
            transport=httpx.MockTransport(self._handler),
        )
        try:
            yield caller
        finally:
            await caller.aclose()


class GatewaySettingsBuilder:
    """Fluent builder producing validated module and composed Gateway settings."""

    def __init__(self) -> None:
        """Initialize the builder with stable local test defaults.

        Args:
            None.
        Return:
            None.
        """
        self._forge_base_url = "https://forge.example.test/api/v1"
        self._orchestration_base_url = "https://orchestration.example.test"
        self._failure_simulation_enabled = False
        self._schedule_daemon_execution_enabled = False
        self._mcp_require_oauth = False
        self._http_timeout_seconds = 5.0
        self._max_connections = 20
        self._max_keepalive_connections = 5
        self._trace_capacity = 50
        self._global_skill_roots: list[str] = []
        self._plugin_skill_roots: list[str] = []
        self._broker_probe_loopback_host: Literal["host.docker.internal"] | None = None
        self._local_auth: LocalAuthConfig = LocalAuthDisabled(mode="disabled")
        self._public_origin: str | None = None
        self._excluded_build_root: str | None = None
        self._rust_build_root: str | None = None
        self._console_media_dir: Path | None = None
        self._runner_url = "http://127.0.0.1:8800"
        self._alexandria_api_url = "http://127.0.0.1:8000"
        self._redis_url = "redis://127.0.0.1:6379/0"
        self._host = "127.0.0.1"
        self._port = 7979
        self._database_url, _ = build_test_database_url()
        self._database_pool_size = 2
        self._database_max_overflow = 2
        self._database_pool_timeout_seconds = 5.0
        self._database_echo = False

    @classmethod
    def unit_isolated(cls) -> Self:
        """Create a unit-test settings builder with daemon execution and local auth disabled."""
        return cls()

    @classmethod
    def prod_parity(
        cls,
        *,
        auth_dir: Path,
        redis_url: str | None = None,
        mcp_require_oauth: bool = True,
    ) -> Self:
        """Create a production-parity settings builder with daemon, local auth, and Redis active."""
        builder = cls()
        builder.with_schedule_daemon_execution(enabled=True)
        builder.with_mcp_require_oauth(enabled=mcp_require_oauth)
        builder.with_local_auth_fallback_dir(path=auth_dir)
        builder.with_redis_url(redis_url or default_test_redis_url())
        return builder

    def with_forge_base_url(self, value: str) -> Self:
        self._forge_base_url = value
        return self

    def with_orchestration_base_url(self, value: str) -> Self:
        self._orchestration_base_url = value
        return self

    def with_failure_simulation(self, *, enabled: bool) -> Self:
        self._failure_simulation_enabled = enabled
        return self

    def with_schedule_daemon_execution(self, *, enabled: bool) -> Self:
        self._schedule_daemon_execution_enabled = enabled
        return self

    def with_mcp_require_oauth(self, *, enabled: bool) -> Self:
        self._mcp_require_oauth = enabled
        return self

    def with_connection_pool(self, *, max_connections: int, max_keepalive: int) -> Self:
        self._max_connections = max_connections
        self._max_keepalive_connections = max_keepalive
        return self

    def with_host(self, host: str) -> Self:
        self._host = host
        return self

    def with_global_skill_roots(self, roots: tuple[str, ...]) -> Self:
        self._global_skill_roots = list(roots)
        return self

    def with_plugin_skill_roots(self, roots: tuple[str, ...]) -> Self:
        self._plugin_skill_roots = list(roots)
        return self

    def with_broker_probe_loopback_host(
        self,
        host: Literal["host.docker.internal"] | None,
    ) -> Self:
        self._broker_probe_loopback_host = host
        return self

    def with_local_auth(self, *, config: LocalAuthConfig) -> Self:
        self._local_auth = config
        return self

    def with_local_auth_fallback_dir(self, *, path: Path | None) -> Self:
        self._local_auth = (
            LocalAuthDisabled(mode="disabled")
            if path is None
            else LocalAuthDirectory(mode="directory", directory=path)
        )
        return self

    def with_public_origin(self, value: str | None) -> Self:
        self._public_origin = value
        return self

    def with_excluded_build_root(self, value: str | None) -> Self:
        self._excluded_build_root = value
        return self

    def with_rust_build_root(self, value: str | None) -> Self:
        self._rust_build_root = value
        return self

    def with_console_media_dir(self, path: Path | None) -> Self:
        self._console_media_dir = path
        return self

    def with_runner_url(self, value: str) -> Self:
        self._runner_url = value
        return self

    def with_alexandria_api_url(self, value: str) -> Self:
        self._alexandria_api_url = value
        return self

    def with_redis_url(self, value: str) -> Self:
        self._redis_url = value
        return self

    def with_database_url(self, value: str) -> Self:
        self._database_url = value
        return self

    def build_forge(self) -> ForgeSettings:
        return ForgeSettings(_env_file=None, forge_base_url=self._forge_base_url)

    def build_orchestration(self) -> OrchestrationSettings:
        return OrchestrationSettings(
            _env_file=None,
            orchestration_base_url=self._orchestration_base_url,
        )

    def build_runtime(self) -> GatewayRuntimeSettings:
        return GatewayRuntimeSettings(
            _env_file=None,
            failure_simulation_enabled=self._failure_simulation_enabled,
            schedule_daemon_execution_enabled=self._schedule_daemon_execution_enabled,
            mcp_require_oauth=self._mcp_require_oauth,
            http_timeout_seconds=self._http_timeout_seconds,
            max_connections=self._max_connections,
            max_keepalive_connections=self._max_keepalive_connections,
            trace_capacity=self._trace_capacity,
            global_skill_roots=self._global_skill_roots,
            plugin_skill_roots=self._plugin_skill_roots,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
            local_auth=self._local_auth,
            public_origin=self._public_origin,
            excluded_build_root=self._excluded_build_root,
            rust_build_root=self._rust_build_root,
            console_media_dir=self._console_media_dir,
            runner_url=self._runner_url,
            alexandria_api_url=self._alexandria_api_url,
            redis_url=self._redis_url,
        )

    def build_server(self) -> GatewayServerSettings:
        return GatewayServerSettings(_env_file=None, host=self._host, port=self._port)

    def build_database(self) -> DatabaseSettings:
        return DatabaseSettings(
            _env_file=None,
            database_url=self._database_url,
            database_pool_size=self._database_pool_size,
            database_max_overflow=self._database_max_overflow,
            database_pool_timeout_seconds=self._database_pool_timeout_seconds,
            database_echo=self._database_echo,
        )

    def build(self) -> GatewaySettings:
        return GatewaySettings(
            forge=self.build_forge(),
            orchestration=self.build_orchestration(),
            runtime=self.build_runtime(),
            database=self.build_database(),
        )


class GatewayTestClientBuilder:
    """Fluent builder assembling Dishka containers and FastAPI TestClients."""

    def __init__(self) -> None:
        self._settings_builder = GatewaySettingsBuilder()
        self._settings_builder.with_redis_url("redis://127.0.0.1:1/0")
        self._redis_enabled = False
        self._redis_key_prefix = f"test:{uuid4().hex}:"
        self._owns_database_schema = True
        self._handler: RequestHandler = _default_handler
        self._runner_config_handler: RequestHandler | None = None
        self._default_headers: dict[str, str] = {}

    def with_bearer_auth(self, token: str) -> Self:
        """Attach a default Authorization Bearer header to built TestClients."""
        self._default_headers["Authorization"] = f"Bearer {token}"
        return self

    def with_local_state(
        self,
        tmp_path: Path,
        *,
        monkeypatch: pytest.MonkeyPatch,
        media_dir: bool = False,
        clear_fallback_dir: bool = True,
    ) -> Self:
        """Isolate GATEWAY_RUNTIME_STATE_DIR (and optional media dir) inside ``tmp_path``."""
        monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
        if media_dir:
            self.with_console_media_dir(tmp_path / "media")
        if clear_fallback_dir:
            self.with_local_auth_fallback_dir(path=None)
        return self

    def with_failure_simulation(self, *, enabled: bool) -> Self:
        self._settings_builder.with_failure_simulation(enabled=enabled)
        return self

    def with_schedule_daemon_execution(self, *, enabled: bool) -> Self:
        self._settings_builder.with_schedule_daemon_execution(enabled=enabled)
        return self

    def with_mcp_require_oauth(self, *, enabled: bool) -> Self:
        self._settings_builder.with_mcp_require_oauth(enabled=enabled)
        return self

    def with_public_origin(self, value: str | None) -> Self:
        self._settings_builder.with_public_origin(value)
        return self

    def with_excluded_build_root(self, value: str | None) -> Self:
        self._settings_builder.with_excluded_build_root(value)
        return self

    def with_rust_build_root(self, value: str | None) -> Self:
        self._settings_builder.with_rust_build_root(value)
        return self

    def with_console_media_dir(self, path: Path | None) -> Self:
        self._settings_builder.with_console_media_dir(path)
        return self

    def with_global_skill_roots(self, roots: tuple[str, ...]) -> Self:
        self._settings_builder.with_global_skill_roots(roots)
        return self

    def with_plugin_skill_roots(self, roots: tuple[str, ...]) -> Self:
        self._settings_builder.with_plugin_skill_roots(roots)
        return self

    def with_broker_probe_loopback_host(
        self,
        host: Literal["host.docker.internal"] | None,
    ) -> Self:
        self._settings_builder.with_broker_probe_loopback_host(host)
        return self

    def with_local_auth_fallback_dir(self, *, path: Path | None) -> Self:
        self._settings_builder.with_local_auth_fallback_dir(path=path)
        return self

    def with_database_url(self, value: str) -> Self:
        self._settings_builder.with_database_url(value)
        self._owns_database_schema = False
        return self

    def with_alexandria_api_url(self, value: str) -> Self:
        self._settings_builder.with_alexandria_api_url(value)
        return self

    def with_redis_url(self, value: str) -> Self:
        self._settings_builder.with_redis_url(value)
        self._redis_enabled = True
        return self

    def with_test_redis(self) -> Self:
        return self.with_redis_url(default_test_redis_url())

    def with_redis_key_prefix(self, prefix: str) -> Self:
        self._redis_key_prefix = prefix
        return self

    def with_handler(self, handler: RequestHandler) -> Self:
        self._handler = handler
        return self

    def with_runner_config_handler(self, handler: RequestHandler) -> Self:
        """Override the shared fake Runner config endpoint for explicit failure contracts."""
        self._runner_config_handler = handler
        return self

    def with_route_table(
        self,
        routes: RouteResponseTable,
        *,
        on_match: Callable[[httpx.Request], None] | None = None,
    ) -> Self:
        def handler(request: httpx.Request) -> httpx.Response:
            matched = routes.get((request.method, request.url.path))
            if matched is None:
                return httpx.Response(404, json={"detail": "not found"})
            if on_match is not None:
                on_match(request)
            status_code, payload = matched
            return httpx.Response(status_code, json=payload)

        self._handler = handler
        return self

    def build_app(self) -> FastAPI:
        settings = self._settings_builder.build()

        def handle_upstream_request(request: httpx.Request) -> httpx.Response:
            is_runner_config_put = request.method == "PUT" and request.url.path == "/v1/cli/config"
            if not is_runner_config_put:
                return self._handler(request)
            if self._runner_config_handler is not None:
                return self._runner_config_handler(request)
            try:
                decoded: JsonValue = json.loads(request.content.decode("utf-8"))
            except UnicodeDecodeError, json.JSONDecodeError:
                return httpx.Response(400, json={"code": "INVALID_SYNTHETIC_RUNNER_CONFIG"})
            if not isinstance(decoded, dict):
                return httpx.Response(400, json={"code": "INVALID_SYNTHETIC_RUNNER_CONFIG"})
            return httpx.Response(200, json=decoded)

        container = make_async_container(
            SharedProvider(settings),
            _MockHttpProvider(
                handle_upstream_request,
                redis_key_prefix=self._redis_key_prefix,
                redis_enabled=self._redis_enabled,
                owns_database_schema=self._owns_database_schema,
            ),
            FastapiProvider(),
        )
        return create_app(settings, container=container)

    def build_client(self) -> TestClient:
        client = TestClient(self.build_app())
        if self._default_headers:
            client.headers.update(self._default_headers)
        return client
