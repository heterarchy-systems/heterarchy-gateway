"""Gateway composition root wiring Dishka DI, routers, exceptions, and lifespan."""

import logging
import sys
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx
from dishka import AsyncContainer, Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Receive, Send
from starlette.types import Scope as AsgiScope

from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.runtime.console_runtime_settings_app import (
    hydrate_runtime_settings_from_database,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.routers.console_router import router as console_router
from app.console.utils.cli_utils import is_direct_local_request
from app.console.utils.runtime_settings_utils import reset_runtime_settings_cache
from app.contract_catalog import create_contract_catalog
from app.diagnostics.application.diagnostics_app import (
    ContractCatalog,
    DiagnosticsApplication,
    DiagnosticsLogConfig,
)
from app.diagnostics.routers.diagnostics_routers import router as diagnostics_router
from app.forge.routers.forge_router import router as forge_router
from app.mixed_module.routers.mixed_module_router import router as mixed_module_router
from app.orchestration.exceptions.orchestration_exceptions import OrchestrationBackendErrorResponse
from app.orchestration.exceptions.realtime_exceptions import OrchestrationRealtimeAdmissionError
from app.orchestration.realtime.snapshot_output_relay import SnapshotOutputRelay
from app.orchestration.routers.orchestration_router import router as orchestration_router
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.base_calling import provide_http_client
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.exception import BaseExcept, ForgeExcept, OrchestrationExcept
from app.shared.health.access_log import HealthAccessLogFilter
from app.shared.health.health_router import create_health_router
from app.shared.health.runner_json_formatter import RunnerJsonLogFormatter
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    SnapshotOutputStreamLimitEnum,
)
from app.shared.ingredient_element.orchestration.realtime_enums import RealtimeHeaderNameEnum
from app.shared.redis.redis_coordination import RedisCoordinationStore
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.gateway_settings import (
    GatewayRuntimeSettings,
    GatewaySettings,
)
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from app.shared.tracing.request_trace import TraceStore
from app.shared.utils.file_safety import is_non_symlink_directory, read_bounded_utf8_text

_LOCAL_FALLBACK_BEARER_MAX_BYTES = 16_384
_RUNTIME_LOG_MAX_BYTES = 10 * 1024 * 1024
_RUNTIME_LOG_BACKUP_COUNT = 3
_DEFAULT_FORGE_CREDENTIAL_FILE = "forge-api.token"
_DEFAULT_OPERATOR_CREDENTIAL_FILE = "operator.token"
_PUBLIC_INGRESS_EXACT_PATHS: tuple[str, ...] = (
    "/health/live",
    "/health/ready",
    "/health/heartbeat",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server",
    "/.well-known/openid-configuration",
    "/oauth/register",
    "/oauth/authorize",
    "/oauth/token",
    "/mcp",
)


def _is_public_ingress_allowed(*, request: Request) -> bool:
    """Report whether an incoming HTTP request is permitted under public-ingress lockdown.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        True for direct local loopback requests or exact public OAuth/MCP/health paths.
    """
    if is_direct_local_request(request=request):
        return True
    result = request.url.path in _PUBLIC_INGRESS_EXACT_PATHS
    return result


class _PublicIngressGuardMiddleware:
    """Pure ASGI ingress guard blocking non-loopback/forwarded access to local-only routes."""

    def __init__(self, app: ASGIApp) -> None:
        """Bind the downstream ASGI application.

        Args:
            app: Wrapped FastAPI/Starlette ASGI application.
        Return:
            None.
        """
        self._app = app

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        """Enforce direct-loopback confinement for all non-public HTTP routes.

        Args:
            scope: ASGI connection scope mapping.
            receive: ASGI receive callable.
            send: ASGI send callable.
        Return:
            None.
        """
        if scope["type"] == "http" and not _is_public_ingress_allowed(request=Request(scope=scope)):
            denied = JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Route is restricted to direct local loopback access."},
            )
            await denied(scope, receive, send)
            return
        await self._app(scope, receive, send)


class SharedProvider(Provider):
    """Dishka provider for shared settings, pooled HTTP client, trace store, and callers."""

    def __init__(self, settings: GatewaySettings) -> None:
        """Bind validated gateway configuration into the provider.

        Args:
            settings: Explicit GatewaySettings configuration.
        Return:
            None.
        """
        super().__init__()
        self._settings = settings

    @provide(scope=Scope.APP)
    def provide_settings(self) -> GatewaySettings:
        """Provide immutable composed gateway configuration.

        Args:
            None.
        Return:
            Bound GatewaySettings instance.
        """
        result = self._settings
        return result

    @provide(scope=Scope.APP)
    def provide_forge_settings(self) -> ForgeSettings:
        """Provide immutable Forge module configuration.

        Args:
            None.
        Return:
            Bound ForgeSettings instance.
        """
        result = self._settings.forge
        return result

    @provide(scope=Scope.APP)
    def provide_orchestration_settings(self) -> OrchestrationSettings:
        """Provide immutable Orchestration module configuration.

        Args:
            None.
        Return:
            Bound OrchestrationSettings instance.
        """
        result = self._settings.orchestration
        return result

    @provide(scope=Scope.APP)
    def provide_runtime_settings(self) -> GatewayRuntimeSettings:
        """Provide immutable gateway runtime policy settings.

        Args:
            None.
        Return:
            Bound GatewayRuntimeSettings instance.
        """
        result = self._settings.runtime
        return result

    @provide(scope=Scope.APP)
    def provide_database_settings(self) -> DatabaseSettings:
        """Provide immutable Gateway PostgreSQL database settings.

        Args:
            None.
        Return:
            Bound DatabaseSettings instance.
        """
        result = self._settings.database
        return result

    @provide(scope=Scope.APP)
    async def provide_console_database(
        self,
        database_settings: DatabaseSettings,
    ) -> AsyncIterator[ConsoleDatabase]:
        """Provide the lazy application-scoped async Console SQLAlchemy owner.

        Args:
            database_settings: Bound DatabaseSettings configuration.
        Return:
            Async iterator yielding and disposing the ConsoleDatabase owner.
        """
        database = ConsoleDatabase.from_settings(settings=database_settings)
        try:
            yield database
        finally:
            await database.dispose()

    @provide(scope=Scope.REQUEST)
    async def provide_console_session(
        self,
        console_database: ConsoleDatabase,
    ) -> AsyncIterator[AsyncSession]:
        """Provide one request-scoped AsyncSession with schema readiness and safe cleanup.

        Args:
            console_database: Shared ConsoleDatabase owner.
        Return:
            Async iterator yielding an uncommitted AsyncSession.
        """
        await console_database.ensure_schema()
        session = console_database.create_session()
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        finally:
            await session.close()

    @provide(scope=Scope.APP)
    async def provide_client(
        self,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AsyncIterator[httpx.AsyncClient]:
        """Provide the bounded asynchronous HTTP client shared across requests.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying timeout and pool bounds.
        Return:
            Async iterator yielding and closing the shared httpx.AsyncClient.
        """
        async for client in provide_http_client(
            timeout_seconds=runtime_settings.http_timeout_seconds,
            max_connections=runtime_settings.max_connections,
            max_keepalive_connections=runtime_settings.max_keepalive_connections,
        ):
            yield client

    @provide(scope=Scope.APP)
    async def provide_redis_pool(
        self,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AsyncIterator[RedisConnectionPool]:
        """Provide the lifespan-owned bounded async RESP2 Redis socket pool.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying the Redis endpoint URL.
        Return:
            Async iterator yielding and cleanly closing the shared RedisConnectionPool.
        """
        pool = RedisConnectionPool(redis_url=runtime_settings.redis_url)
        try:
            yield pool
        finally:
            await pool.aclose()

    @provide(scope=Scope.APP)
    def provide_redis_cache_store(
        self,
        redis_pool: RedisConnectionPool,
    ) -> RedisCacheStore:
        """Provide the application-scoped typed Redis cache and single-flight store.

        Args:
            redis_pool: Shared lifespan-owned RedisConnectionPool.
        Return:
            Configured RedisCacheStore instance.
        """
        store = RedisCacheStore(pool=redis_pool)
        return store

    @provide(scope=Scope.APP)
    def provide_redis_coordination_store(
        self,
        redis_pool: RedisConnectionPool,
    ) -> RedisCoordinationStore:
        """Provide the application-scoped atomic Redis secret and rate-limit store.

        Args:
            redis_pool: Shared lifespan-owned RedisConnectionPool.
        Return:
            Configured RedisCoordinationStore instance.
        """
        store = RedisCoordinationStore(pool=redis_pool)
        return store

    @provide(scope=Scope.APP)
    def provide_trace_store(self, runtime_settings: GatewayRuntimeSettings) -> TraceStore:
        """Provide bounded in-memory request trace storage.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying trace retention capacity.
        Return:
            Initialized TraceStore instance.
        """
        store = TraceStore(capacity=runtime_settings.trace_capacity)
        return store

    @provide(scope=Scope.APP)
    def provide_contract_catalog(self) -> ContractCatalog:
        """Provide composition-bound public response schemas for diagnostics.

        Args:
            None.
        Return:
            Immutable ContractCatalog mapping contract names to schema models.
        """
        result = ContractCatalog(schemas=create_contract_catalog())
        return result

    @provide(scope=Scope.APP)
    def provide_diagnostics_log_config(
        self,
        runtime_settings: GatewayRuntimeSettings,
    ) -> DiagnosticsLogConfig:
        """Provide resolved local daemon log locations for diagnostics.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying optional log overrides.
        Return:
            Immutable DiagnosticsLogConfig instance.
        """
        log_dir = (
            runtime_settings.runtime_log_dir or Path.home() / ".heterarchy" / "runtime" / "logs"
        ).expanduser()
        log_file = runtime_settings.runtime_log_file
        resolved_gateway_log = log_file.expanduser() if log_file is not None else None
        result = DiagnosticsLogConfig(
            log_dir=log_dir,
            gateway_log_file=resolved_gateway_log,
            orchestration_log_filename=runtime_settings.orchestration_log_filename,
        )
        return result

    @provide(scope=Scope.APP)
    def provide_diagnostics_application(
        self,
        catalog: ContractCatalog,
        log_config: DiagnosticsLogConfig,
        trace_store: TraceStore,
    ) -> DiagnosticsApplication:
        """Provide the application-scoped diagnostics use-case handler.

        Args:
            catalog: Composition-bound public response contract catalog.
            log_config: Resolved local daemon log path configuration.
            trace_store: Shared bounded in-memory request trace store.
        Return:
            Configured DiagnosticsApplication instance.
        """
        result = DiagnosticsApplication(
            catalog=catalog,
            log_config=log_config,
            trace_store=trace_store,
        )
        return result

    @provide(scope=Scope.APP)
    async def provide_notification_reconciler(
        self,
        runtime_settings: GatewayRuntimeSettings,
        orchestration_settings: OrchestrationSettings,
        client: httpx.AsyncClient,
    ) -> AsyncIterator[ConsoleNotificationReconciler]:
        """Provide the lifespan-bound screenless Discussion notification reconciler.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying the Redis endpoint.
            orchestration_settings: Bound OrchestrationSettings supplying the base URL.
            client: Shared lifespan-managed async HTTP client.
        Return:
            Async iterator yielding and cleanly stopping the ConsoleNotificationReconciler.
        """
        reconciler = ConsoleNotificationReconciler(
            redis_url=runtime_settings.redis_url,
            orchestration_base_url=orchestration_settings.orchestration_base_url,
            fallback_authorization_loader=lambda: _read_local_fallback_bearer(
                fallback_dir=runtime_settings.local_auth_fallback_dir,
                token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
            ),
        )
        reconciler.start(client=client)
        try:
            yield reconciler
        finally:
            await reconciler.aclose()

    @provide(scope=Scope.APP)
    async def provide_console_schedule_runner(
        self,
        console_database: ConsoleDatabase,
        runtime_settings: GatewayRuntimeSettings,
        forge_settings: ForgeSettings,
        orchestration_settings: OrchestrationSettings,
        runner_calling: RunnerCalling,
        project_lock_registry: KeyedProjectLockRegistry,
        client: httpx.AsyncClient,
    ) -> AsyncIterator[ConsoleScheduleRunner]:
        """Own and join the local schedule admission and execution daemon for the lifespan.

        Args:
            console_database: Application-scoped durable Console database owner.
            runtime_settings: Gateway runtime policy controlling daemon execution.
            forge_settings: Bound Forge origin settings.
            orchestration_settings: Bound Orchestration origin settings.
            runner_calling: Pooled Runner caller for scheduled CLI chat turns.
            project_lock_registry: Canonical lock registry for ephemeral write DAG runs.
            client: Shared lifespan-managed async HTTP client.
        Return:
            An application-owned schedule runner daemon.
        """
        runner = ConsoleScheduleRunner(
            database=console_database,
            runtime_settings=runtime_settings,
            runner_calling=runner_calling,
            lock_registry=project_lock_registry,
            forge_caller_factory=lambda: ForgeCalling(
                client=client,
                base_url=forge_settings.forge_base_url,
                authorization=_read_local_fallback_bearer(
                    fallback_dir=runtime_settings.local_auth_fallback_dir,
                    token_filename=_DEFAULT_FORGE_CREDENTIAL_FILE,
                ),
            ),
            orchestration_caller_factory=lambda: OrchestrationCalling(
                client=client,
                base_url=orchestration_settings.orchestration_base_url,
                authorization=_read_local_fallback_bearer(
                    fallback_dir=runtime_settings.local_auth_fallback_dir,
                    token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
                ),
            ),
        )
        runner.start()
        try:
            yield runner
        finally:
            await runner.aclose()

    @provide(scope=Scope.APP)
    def provide_snapshot_output_relay(self) -> SnapshotOutputRelay:
        """Provide bounded in-memory snapshot output catch-up and live tail relay.

        Args:
            None.
        Return:
            Initialized SnapshotOutputRelay instance.
        """
        relay = SnapshotOutputRelay(
            max_streams=SnapshotOutputStreamLimitEnum.MAX_STREAMS,
            max_buffer_bytes=SnapshotOutputStreamLimitEnum.MAX_BUFFER_BYTES,
        )
        return relay

    @provide(scope=Scope.APP)
    def provide_project_lock_registry(self) -> KeyedProjectLockRegistry:
        """Provide the application-scoped canonical lock registry for Console projects.

        Args:
            None.
        Return:
            Initialized KeyedProjectLockRegistry instance.
        """
        registry = KeyedProjectLockRegistry()
        return registry

    @provide(scope=Scope.REQUEST)
    def provide_forge_calling(
        self,
        client: httpx.AsyncClient,
        forge_settings: ForgeSettings,
        runtime_settings: GatewayRuntimeSettings,
        request: Request,
    ) -> ForgeCalling:
        """Provide a request-scoped Forge upstream caller.

        Args:
            client: Shared bounded asynchronous HTTP client.
            forge_settings: Bound ForgeSettings supplying the Forge base URL.
            runtime_settings: Bound GatewayRuntimeSettings supplying local auth fallback policy.
            request: Current HTTP request carrying caller-scoped authorization.
        Return:
            Configured ForgeCalling instance.
        """
        authorization = _forwarded_authorization(
            request=request,
            mixed_header_name="x-forge-authorization",
            local_auth_fallback_dir=runtime_settings.local_auth_fallback_dir,
        )
        caller = ForgeCalling(
            client=client,
            base_url=forge_settings.forge_base_url,
            authorization=authorization,
        )
        return caller

    @provide(scope=Scope.REQUEST)
    def provide_orchestration_calling(
        self,
        client: httpx.AsyncClient,
        orchestration_settings: OrchestrationSettings,
        runtime_settings: GatewayRuntimeSettings,
        request: Request,
    ) -> OrchestrationCalling:
        """Provide a request-scoped Orchestration upstream caller.

        Args:
            client: Shared bounded asynchronous HTTP client.
            orchestration_settings: Bound OrchestrationSettings supplying the base URL.
            runtime_settings: Bound GatewayRuntimeSettings supplying local auth fallback policy.
            request: Current HTTP request carrying caller-scoped authorization.
        Return:
            Configured OrchestrationCalling instance.
        """
        authorization = _forwarded_authorization(
            request=request,
            mixed_header_name="x-orchestration-authorization",
            local_auth_fallback_dir=runtime_settings.local_auth_fallback_dir,
        )
        raw_session_id = request.headers.get(RealtimeHeaderNameEnum.SESSION_ID.value)
        session_id = raw_session_id if raw_session_id and raw_session_id.strip() else None
        caller = OrchestrationCalling(
            client=client,
            base_url=orchestration_settings.orchestration_base_url,
            authorization=authorization,
            session_id=session_id,
        )
        return caller

    @provide(scope=Scope.APP)
    def provide_runner_calling(
        self,
        client: httpx.AsyncClient,
        runtime_settings: GatewayRuntimeSettings,
    ) -> RunnerCalling:
        """Provide the pooled Runner JSON upstream caller.

        Args:
            client: Shared bounded asynchronous HTTP client.
            runtime_settings: Runtime settings supplying the validated Runner loopback origin.
        Return:
            Configured RunnerCalling instance bound to the lifespan HTTP pool.
        """
        caller = RunnerCalling(
            client=client,
            base_url=runtime_settings.runner_url,
        )
        return caller

    @provide(scope=Scope.APP)
    def provide_alexandria_calling(
        self,
        client: httpx.AsyncClient,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AlexandriaCalling:
        """Provide the pooled Alexandria JSON upstream caller.

        Args:
            client: Shared bounded asynchronous HTTP client.
            runtime_settings: Runtime settings supplying the validated Alexandria API origin.
        Return:
            Configured AlexandriaCalling instance bound to the lifespan HTTP pool.
        """
        caller = AlexandriaCalling(
            client=client,
            base_url=runtime_settings.alexandria_api_url,
        )
        return caller

    @provide(scope=Scope.APP)
    def provide_runner_stream_calling(
        self,
        client: httpx.AsyncClient,
        runtime_settings: GatewayRuntimeSettings,
    ) -> RunnerStreamCalling:
        """Provide the pooled Runner SSE streaming upstream caller.

        Args:
            client: Shared bounded asynchronous HTTP client.
            runtime_settings: Runtime settings supplying Runner origin and timeouts.
        Return:
            Configured RunnerStreamCalling instance bound to the lifespan HTTP pool.
        """
        caller = RunnerStreamCalling(
            client=client,
            base_url=runtime_settings.runner_url,
            timeout_seconds=runtime_settings.http_timeout_seconds,
        )
        return caller

    @provide(scope=Scope.REQUEST)
    async def provide_orchestration_event_calling(
        self,
        orchestration_settings: OrchestrationSettings,
        runtime_settings: GatewayRuntimeSettings,
        request: Request,
    ) -> AsyncIterator[OrchestrationEventCalling]:
        """Own the isolated HTTP client for one request's event subscription.

        Args:
            orchestration_settings: Source Orchestration origin.
            runtime_settings: Bounded connection and request-phase timeout policy.
            request: Current request carrying its backend credential.
        Return:
            Event caller closed when the request finishes or disconnects.
        """
        caller = OrchestrationEventCalling(
            base_url=orchestration_settings.orchestration_base_url,
            authorization=_forwarded_authorization(
                request=request,
                mixed_header_name="x-orchestration-authorization",
                local_auth_fallback_dir=runtime_settings.local_auth_fallback_dir,
            ),
            timeout_seconds=runtime_settings.http_timeout_seconds,
            transport=None,
        )
        try:
            yield caller
        finally:
            await caller.aclose()


def _read_local_fallback_bearer(
    *,
    fallback_dir: Path | None,
    token_filename: str,
) -> str | None:
    """Read an optional local runtime bearer token from immutable GatewayRuntimeSettings.

    Args:
        fallback_dir: Validated immutable local auth fallback directory, or None when disabled.
        token_filename: Token file name inside ``fallback_dir``.
    Return:
        Formatted Bearer token header value, or None if disabled/missing/unsafe.
    """
    if fallback_dir is None or not is_non_symlink_directory(path=fallback_dir):
        return None
    token_path = fallback_dir / token_filename
    raw_text = read_bounded_utf8_text(
        path=token_path,
        max_bytes=_LOCAL_FALLBACK_BEARER_MAX_BYTES,
    )
    raw = "" if raw_text is None else raw_text.strip()
    if not raw:
        return None
    result = raw if raw.startswith("Bearer ") else f"Bearer {raw}"
    return result


def _forwarded_authorization(
    *,
    request: Request,
    mixed_header_name: str,
    local_auth_fallback_dir: Path | None,
) -> str | None:
    """Select one request-scoped bearer credential for a backend owner.

    Args:
        request: Current Gateway request.
        mixed_header_name: Backend-specific header used by mixed composition routes.
        local_auth_fallback_dir: Immutable local loopback auth fallback directory or None.
    Return:
        The selected authorization value, if the caller supplied one or a local fallback is set.
    """
    path = request.url.path
    if path.startswith("/mixed/"):
        authorization = request.headers.get(mixed_header_name)
    elif path.startswith("/diagnostics/console/"):
        if mixed_header_name == "x-forge-authorization":
            authorization = request.headers.get("x-forge-authorization")
        else:
            authorization = request.headers.get(mixed_header_name) or request.headers.get(
                "authorization"
            )
    elif path.startswith("/orchestrations/") and mixed_header_name == "x-forge-authorization":
        # Authorization on these paths is the Orchestration bearer; Forge rejects it.
        authorization = request.headers.get("x-forge-authorization")
    else:
        authorization = request.headers.get("authorization")
    if authorization is not None and authorization.strip():
        return authorization
    if not is_direct_local_request(request=request):
        return None
    token_filename = (
        _DEFAULT_FORGE_CREDENTIAL_FILE
        if mixed_header_name == "x-forge-authorization"
        else _DEFAULT_OPERATOR_CREDENTIAL_FILE
    )
    fallback = _read_local_fallback_bearer(
        fallback_dir=local_auth_fallback_dir,
        token_filename=token_filename,
    )
    return fallback


def _assert_no_gil() -> None:
    if sys._is_gil_enabled():
        raise RuntimeError("heterarchy-gateway requires free-threaded Python (no-GIL)")


def _is_stdio_stream_handler(*, handler: logging.Handler) -> bool:
    """Report whether a logging handler writes directly to process stdout or stderr.

    Args:
        handler: Candidate logging handler attached to a Uvicorn logger.
    Return:
        True for non-file StreamHandler instances targeting sys.stdout or sys.stderr.
    """
    if isinstance(handler, logging.FileHandler) or not isinstance(handler, logging.StreamHandler):
        return False
    return handler.stream in (sys.stdout, sys.stderr)


@dataclass(frozen=True, slots=True, kw_only=True)
class _RuntimeLoggingBindings:
    """Lifespan-scoped runtime log handlers, filters, and saved formatters for clean teardown."""

    access_logger: logging.Logger
    health_filter: HealthAccessLogFilter
    file_handler: RotatingFileHandler | None
    file_loggers: tuple[logging.Logger, ...]
    detached_access_streams: tuple[logging.Handler, ...]
    replaced_formatters: tuple[tuple[logging.Handler, logging.Formatter | None], ...]


def _attach_runtime_logging(*, log_file: Path | None) -> _RuntimeLoggingBindings:
    """Configure Runner-compatible structured JSON logging for gateway stdio and file outputs.

    Args:
        log_file: Optional expanded rotating runtime log file path.
    Return:
        Immutable _RuntimeLoggingBindings snapshot used to restore logger state on shutdown.
    """
    json_formatter = RunnerJsonLogFormatter()
    access_logger = logging.getLogger("uvicorn.access")
    error_logger = logging.getLogger("uvicorn.error")
    uvicorn_logger = logging.getLogger("uvicorn")
    app_logger = logging.getLogger("app")
    health_filter = HealthAccessLogFilter()
    access_logger.addFilter(health_filter)

    stdio_targets: tuple[logging.Logger, ...] = (
        (error_logger, uvicorn_logger, app_logger)
        if log_file is not None
        else (access_logger, error_logger, uvicorn_logger, app_logger)
    )
    replaced_formatters: list[tuple[logging.Handler, logging.Formatter | None]] = []
    seen_handler_ids: set[int] = set()
    for target_logger in stdio_targets:
        for handler in list(target_logger.handlers):
            handler_id = id(handler)
            if handler_id in seen_handler_ids or not _is_stdio_stream_handler(handler=handler):
                continue
            seen_handler_ids.add(handler_id)
            replaced_formatters.append((handler, handler.formatter))
            handler.setFormatter(json_formatter)

    file_handler: RotatingFileHandler | None = None
    file_loggers: list[logging.Logger] = []
    detached_access_streams: list[logging.Handler] = []
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=_RUNTIME_LOG_MAX_BYTES,
            backupCount=_RUNTIME_LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(json_formatter)
        for handler in list(access_logger.handlers):
            if _is_stdio_stream_handler(handler=handler):
                access_logger.removeHandler(handler)
                detached_access_streams.append(handler)
        for target_logger in (access_logger, error_logger, app_logger):
            if file_handler not in target_logger.handlers:
                target_logger.addHandler(file_handler)
                file_loggers.append(target_logger)

    result = _RuntimeLoggingBindings(
        access_logger=access_logger,
        health_filter=health_filter,
        file_handler=file_handler,
        file_loggers=tuple(file_loggers),
        detached_access_streams=tuple(detached_access_streams),
        replaced_formatters=tuple(replaced_formatters),
    )
    return result


def _detach_runtime_logging(*, bindings: _RuntimeLoggingBindings) -> None:
    """Remove lifespan-attached handlers/filters and restore original stdio formatters.

    Args:
        bindings: Snapshot returned by _attach_runtime_logging.
    Return:
        None.
    """
    bindings.access_logger.removeFilter(bindings.health_filter)
    if bindings.file_handler is not None:
        for target_logger in bindings.file_loggers:
            target_logger.removeHandler(bindings.file_handler)
        bindings.file_handler.close()
    for handler in bindings.detached_access_streams:
        bindings.access_logger.addHandler(handler)
    for handler, original_formatter in bindings.replaced_formatters:
        handler.setFormatter(original_formatter)


def _json_error_response(
    *,
    status_code: int,
    body: BaseModel,
    retry_after: str | None = None,
) -> JSONResponse:
    """Serialize a validated error schema into a FastAPI JSONResponse.

    Args:
        status_code: HTTP status code for the error response.
        body: Validated Pydantic error response model.
        retry_after: Optional Retry-After header value.
    Return:
        JSONResponse carrying serialized model content and optional headers.
    """
    headers = {"Retry-After": retry_after} if retry_after is not None else None
    result = JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json"),
        headers=headers,
    )
    return result


async def _handle_forge_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ForgeExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_forge_error_response(),
    )
    return result


async def _handle_orchestration_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, OrchestrationExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_orchestration_error_response(),
    )
    return result


async def _handle_realtime_admission_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Preserve the source JSON rejection and its reconnect advice before streaming.

    Args:
        _request: Current event subscription request.
        exc: Typed realtime admission error raised before response headers.
    Return:
        Validated source error response retaining its HTTP status and Retry-After.
    """
    if not isinstance(exc, OrchestrationRealtimeAdmissionError):
        raise exc
    payload = OrchestrationBackendErrorResponse.model_validate(exc.error.to_dict())
    result = _json_error_response(
        status_code=exc.status_code,
        body=payload,
        retry_after=exc.retry_after,
    )
    return result


async def _handle_base_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, BaseExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_error_response(),
    )
    return result


def create_app(
    settings: GatewaySettings | None = None,
    *,
    container: AsyncContainer | None = None,
) -> FastAPI:
    """Build and wire the FastAPI gateway application with Dishka dependency injection.

    Args:
        settings: Explicit gateway configuration; loaded from env when invoked as uvicorn factory.
        container: Optional pre-built Dishka AsyncContainer for tests or custom bindings.
    Return:
        Configured FastAPI application instance.
    """
    resolved_settings = settings if settings is not None else GatewaySettings.from_env()
    app_container = (
        container
        if container is not None
        else make_async_container(SharedProvider(settings=resolved_settings), FastapiProvider())
    )
    runtime_settings = resolved_settings.runtime
    log_file = runtime_settings.runtime_log_file
    if log_file is not None:
        log_file = log_file.expanduser()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        _assert_no_gil()
        reset_runtime_settings_cache()
        logging_bindings = _attach_runtime_logging(log_file=log_file)
        try:
            console_database = await app_container.get(ConsoleDatabase)
            http_client = await app_container.get(httpx.AsyncClient)
            startup_orch_calling = OrchestrationCalling(
                client=http_client,
                base_url=resolved_settings.orchestration.orchestration_base_url,
                authorization=_read_local_fallback_bearer(
                    fallback_dir=runtime_settings.local_auth_fallback_dir,
                    token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
                ),
            )
            await hydrate_runtime_settings_from_database(
                database=console_database,
                orchestration_calling=startup_orch_calling,
            )
            await app_container.get(ConsoleNotificationReconciler)
            await app_container.get(ConsoleScheduleRunner)
            yield
        finally:
            reset_runtime_settings_cache()
            _detach_runtime_logging(bindings=logging_bindings)
            await app_container.close()

    fastapi_app = FastAPI(title="Heterarchy Gateway BFF", lifespan=lifespan)
    fastapi_app.add_middleware(_PublicIngressGuardMiddleware)
    fastapi_app.add_exception_handler(ForgeExcept, _handle_forge_exception)
    fastapi_app.add_exception_handler(OrchestrationExcept, _handle_orchestration_exception)
    fastapi_app.add_exception_handler(BaseExcept, _handle_base_exception)
    fastapi_app.add_exception_handler(
        OrchestrationRealtimeAdmissionError, _handle_realtime_admission_exception
    )

    async def check_database() -> None:
        database = await app_container.get(ConsoleDatabase)
        await database.check_connection()

    fastapi_app.include_router(create_health_router(check_database))
    fastapi_app.include_router(forge_router)
    fastapi_app.include_router(orchestration_router)
    fastapi_app.include_router(mixed_module_router)
    fastapi_app.include_router(diagnostics_router)
    fastapi_app.include_router(console_router)
    setup_dishka(app_container, fastapi_app)
    return fastapi_app
