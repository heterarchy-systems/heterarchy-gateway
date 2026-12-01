"""Typed builders and mock transport providers for Gateway HTTP route tests."""

from collections.abc import AsyncIterator, Callable
from typing import Literal, Self

import httpx
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.bootstrap import SharedProvider, _forwarded_authorization, create_app
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.gateway_settings import (
    GatewayRuntimeSettings,
    GatewayServerSettings,
    GatewaySettings,
)
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from app.shared.types.base_types import JsonValue

type RequestHandler = Callable[[httpx.Request], httpx.Response]
type RouteResponseTable = dict[tuple[str, str], tuple[int, JsonValue]]


def _default_handler(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, json={"detail": "not found"})


class _MockHttpProvider(Provider):
    def __init__(self, handler: RequestHandler) -> None:
        super().__init__()
        self._handler = handler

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
            authorization=_forwarded_authorization(request, "x-orchestration-authorization"),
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
        self._http_timeout_seconds = 5.0
        self._max_connections = 20
        self._max_keepalive_connections = 5
        self._trace_capacity = 50
        self._global_skill_roots: list[str] = []
        self._plugin_skill_roots: list[str] = []
        self._broker_probe_loopback_host: Literal["host.docker.internal"] | None = None
        self._runner_url = "http://127.0.0.1:8800"
        self._alexandria_api_url = "http://127.0.0.1:8000"
        self._redis_url = "redis://127.0.0.1:6379/0"
        self._host = "127.0.0.1"
        self._port = 7979
        self._database_url = "sqlite+aiosqlite:///:memory:"
        self._database_pool_size = 5
        self._database_max_overflow = 5
        self._database_pool_timeout_seconds = 5.0
        self._database_echo = False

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
            http_timeout_seconds=self._http_timeout_seconds,
            max_connections=self._max_connections,
            max_keepalive_connections=self._max_keepalive_connections,
            trace_capacity=self._trace_capacity,
            global_skill_roots=self._global_skill_roots,
            plugin_skill_roots=self._plugin_skill_roots,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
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
        self._handler: RequestHandler = _default_handler

    def with_failure_simulation(self, *, enabled: bool) -> Self:
        self._settings_builder.with_failure_simulation(enabled=enabled)
        return self

    def with_schedule_daemon_execution(self, *, enabled: bool) -> Self:
        self._settings_builder.with_schedule_daemon_execution(enabled=enabled)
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

    def with_database_url(self, value: str) -> Self:
        self._settings_builder.with_database_url(value)
        return self

    def with_alexandria_api_url(self, value: str) -> Self:
        self._settings_builder.with_alexandria_api_url(value)
        return self

    def with_redis_url(self, value: str) -> Self:
        self._settings_builder.with_redis_url(value)
        return self

    def with_handler(self, handler: RequestHandler) -> Self:
        self._handler = handler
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
        container = make_async_container(
            SharedProvider(settings),
            _MockHttpProvider(self._handler),
            FastapiProvider(),
        )
        return create_app(settings, container=container)

    def build_client(self) -> TestClient:
        return TestClient(self.build_app())
