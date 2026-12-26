"""Dishka SharedProvider and forwarded operator credential helpers."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from dishka import Provider, Scope, provide
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.utils.cli_utils import is_direct_local_request
from app.contract_catalog import create_contract_catalog
from app.diagnostics.application.diagnostics_app import (
    ContractCatalog,
    DiagnosticsApplication,
    DiagnosticsLogConfig,
)
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.base_calling import provide_http_client
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    HealthCheckStatusEnum,
)
from app.shared.ingredient_element.gateway.redis_cache_enums import (
    RedisKeyPrefixEnum,
    RedisPoolBudgetEnum,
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
    LocalAuthConfig,
    LocalAuthDirectory,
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
        pool = RedisConnectionPool(
            redis_url=runtime_settings.redis_url,
            max_size=int(RedisPoolBudgetEnum.DEFAULT_MAX_SIZE),
            connect_timeout_seconds=float(RedisPoolBudgetEnum.DEFAULT_CONNECT_TIMEOUT_MS) / 1000.0,
            command_timeout_seconds=float(RedisPoolBudgetEnum.DEFAULT_COMMAND_TIMEOUT_MS) / 1000.0,
            key_prefix=RedisKeyPrefixEnum.PRODUCTION_ROOT.value,
        )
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
        redis_pool: RedisConnectionPool,
    ) -> AsyncIterator[ConsoleNotificationReconciler]:
        """Provide the lifespan-bound screenless Discussion notification reconciler.

        Args:
            runtime_settings: Bound GatewayRuntimeSettings supplying the Redis endpoint.
            orchestration_settings: Bound OrchestrationSettings supplying the base URL.
            client: Shared lifespan-managed async HTTP client.
            redis_pool: Shared RedisConnectionPool for bounded notification publishing.
        Return:
            Async iterator yielding and cleanly stopping the ConsoleNotificationReconciler.
        """
        reconciler = ConsoleNotificationReconciler(
            orchestration_base_url=orchestration_settings.orchestration_base_url,
            client=client,
            redis_pool=redis_pool,
            fallback_authorization_loader=lambda: _read_local_fallback_bearer(
                local_auth=runtime_settings.local_auth,
                token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
            ),
        )
        reconciler.start()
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
                    local_auth=runtime_settings.local_auth,
                    token_filename=_DEFAULT_FORGE_CREDENTIAL_FILE,
                ),
                trace=None,
            ),
            orchestration_caller_factory=lambda: OrchestrationCalling(
                client=client,
                base_url=orchestration_settings.orchestration_base_url,
                authorization=_read_local_fallback_bearer(
                    local_auth=runtime_settings.local_auth,
                    token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
                ),
                trace=None,
                session_id=None,
            ),
        )
        runner.start()
        try:
            yield runner
        finally:
            await runner.aclose()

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
            local_auth=runtime_settings.local_auth,
        )
        caller = ForgeCalling(
            client=client,
            base_url=forge_settings.forge_base_url,
            authorization=authorization,
            trace=None,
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
            local_auth=runtime_settings.local_auth,
        )
        raw_session_id = request.headers.get(RealtimeHeaderNameEnum.SESSION_ID.value)
        session_id = raw_session_id if raw_session_id and raw_session_id.strip() else None
        caller = OrchestrationCalling(
            client=client,
            base_url=orchestration_settings.orchestration_base_url,
            authorization=authorization,
            session_id=session_id,
            trace=None,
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
                local_auth=runtime_settings.local_auth,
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
    local_auth: LocalAuthConfig,
    token_filename: str,
) -> str | None:
    """Read an optional local runtime bearer token from discriminated LocalAuthConfig.

    Args:
        local_auth: Discriminated LocalAuthDisabled or LocalAuthDirectory config.
        token_filename: Token file name inside the local auth directory.
    Return:
        Formatted Bearer token header value, or None if disabled/missing/unsafe.
    """
    if not isinstance(local_auth, LocalAuthDirectory):
        return None
    fallback_dir = local_auth.directory
    if not is_non_symlink_directory(path=fallback_dir):
        return None
    token_path = fallback_dir / token_filename
    raw_text = read_bounded_utf8_text(
        path=token_path,
        max_bytes=_LOCAL_FALLBACK_BEARER_MAX_BYTES,
        allow_symlinks=False,
    )
    raw = "" if raw_text is None else raw_text.strip()
    if not raw:
        return None
    result = raw if raw.startswith("Bearer ") else f"Bearer {raw}"
    return result


def _local_auth_health_status(
    *,
    local_auth: LocalAuthConfig,
    daemon_enabled: bool,
) -> HealthCheckStatusEnum:
    """Report readiness of local operator/forge token files for health probes.

    Args:
        local_auth: Discriminated LocalAuthConfig from GatewayRuntimeSettings.
        daemon_enabled: Whether local schedule daemon execution is active.
    Return:
        HealthCheckStatusEnum (OK, DISABLED, or UNAVAILABLE).
    """
    if not isinstance(local_auth, LocalAuthDirectory):
        return (
            HealthCheckStatusEnum.UNAVAILABLE if daemon_enabled else HealthCheckStatusEnum.DISABLED
        )
    operator_ok = (
        _read_local_fallback_bearer(
            local_auth=local_auth,
            token_filename=_DEFAULT_OPERATOR_CREDENTIAL_FILE,
        )
        is not None
    )
    forge_ok = (
        _read_local_fallback_bearer(
            local_auth=local_auth,
            token_filename=_DEFAULT_FORGE_CREDENTIAL_FILE,
        )
        is not None
    )
    if operator_ok and forge_ok:
        return HealthCheckStatusEnum.OK
    return HealthCheckStatusEnum.UNAVAILABLE


def _require_daemon_local_auth_tokens(*, local_auth: LocalAuthConfig) -> None:
    """Fail fast at startup when schedule daemon execution lacks readable local token files.

    Args:
        local_auth: Discriminated LocalAuthConfig from GatewayRuntimeSettings.
    Return:
        None when both operator.token and forge-api.token are readable.
    Raises:
        RuntimeError: Local auth directory or required token files are missing/unreadable.
    """
    if _local_auth_health_status(local_auth=local_auth, daemon_enabled=True) != "ok":
        raise RuntimeError(
            "schedule_daemon_execution_enabled=True requires readable "
            f"{_DEFAULT_OPERATOR_CREDENTIAL_FILE} and {_DEFAULT_FORGE_CREDENTIAL_FILE} "
            "inside the configured local_auth directory"
        )


def _forwarded_authorization(
    *,
    request: Request,
    mixed_header_name: str,
    local_auth: LocalAuthConfig,
) -> str | None:
    """Select one request-scoped bearer credential for a backend owner.

    Args:
        request: Current Gateway request.
        mixed_header_name: Backend-specific header used by mixed composition routes.
        local_auth: Discriminated LocalAuthConfig from GatewayRuntimeSettings.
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
        local_auth=local_auth,
        token_filename=token_filename,
    )
    return fallback
