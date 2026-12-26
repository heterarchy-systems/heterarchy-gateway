"""Application composition root wiring Dishka providers, middleware, and routers."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
from dishka import AsyncContainer, make_async_container
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI

from app.bootstrap_providers import (
    SharedProvider,
    _local_auth_health_status,
    _read_local_fallback_bearer,
    _require_daemon_local_auth_tokens,
)
from app.bootstrap_runtime import (
    _assert_no_gil,
    _attach_runtime_logging,
    _detach_runtime_logging,
    _handle_base_exception,
    _handle_forge_exception,
    _handle_orchestration_exception,
    _handle_realtime_admission_exception,
    _PublicIngressGuardMiddleware,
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
from app.console.utils.runtime_settings_utils import (
    reset_runtime_settings_cache,
    sync_runtime_env_defaults,
)
from app.diagnostics.routers.diagnostics_routers import router as diagnostics_router
from app.forge.routers.forge_router import router as forge_router
from app.mixed_module.routers.mixed_module_router import router as mixed_module_router
from app.orchestration.exceptions.realtime_exceptions import OrchestrationRealtimeAdmissionError
from app.orchestration.routers.orchestration_router import router as orchestration_router
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, ForgeExcept, OrchestrationExcept
from app.shared.health.health_router import create_health_router
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    HealthCheckStatusEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import RedisRespError
from app.shared.settings_modules.gateway_settings import (
    GatewaySettings,
)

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
    sync_runtime_env_defaults(
        public_origin=runtime_settings.public_origin,
        excluded_build_root=runtime_settings.excluded_build_root,
        rust_build_root=runtime_settings.rust_build_root,
        console_media_dir=runtime_settings.console_media_dir,
    )
    log_file = runtime_settings.runtime_log_file
    if log_file is not None:
        log_file = log_file.expanduser()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        _assert_no_gil()
        reset_runtime_settings_cache()
        sync_runtime_env_defaults(
            public_origin=runtime_settings.public_origin,
            excluded_build_root=runtime_settings.excluded_build_root,
            rust_build_root=runtime_settings.rust_build_root,
            console_media_dir=runtime_settings.console_media_dir,
        )
        if runtime_settings.schedule_daemon_execution_enabled:
            _require_daemon_local_auth_tokens(local_auth=runtime_settings.local_auth)
        logging_bindings = _attach_runtime_logging(log_file=log_file)
        try:
            console_database = await app_container.get(ConsoleDatabase)
            http_client = await app_container.get(httpx.AsyncClient)
            startup_orch_calling = OrchestrationCalling(
                client=http_client,
                base_url=resolved_settings.orchestration.orchestration_base_url,
                authorization=_read_local_fallback_bearer(
                    local_auth=runtime_settings.local_auth,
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

    async def check_redis() -> HealthCheckStatusEnum:
        pool = await app_container.get(RedisConnectionPool)
        if not pool.config.enabled:
            return HealthCheckStatusEnum.DISABLED
        try:
            reply = await pool.execute_command(parts=("PING",), timeout_seconds=1.5)
        except RedisRespError, OSError, TimeoutError:
            return HealthCheckStatusEnum.UNAVAILABLE
        return HealthCheckStatusEnum.OK if reply == "PONG" else HealthCheckStatusEnum.UNAVAILABLE

    def check_local_auth() -> HealthCheckStatusEnum:
        return _local_auth_health_status(
            local_auth=runtime_settings.local_auth,
            daemon_enabled=runtime_settings.schedule_daemon_execution_enabled,
        )

    fastapi_app.include_router(
        create_health_router(
            check_database=check_database,
            check_redis=check_redis,
            check_local_auth=check_local_auth,
        )
    )
    fastapi_app.include_router(forge_router)
    fastapi_app.include_router(orchestration_router)
    fastapi_app.include_router(mixed_module_router)
    fastapi_app.include_router(diagnostics_router)
    fastapi_app.include_router(console_router)
    setup_dishka(app_container, fastapi_app)
    return fastapi_app
