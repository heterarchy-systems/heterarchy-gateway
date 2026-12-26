"""HTTP route entry points for Console CLI executable detection and path registration."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_cli_app import (
    ConsoleCliQuotasApplication,
    ConsoleCliSettingsApplication,
)
from app.console.application.runtime.console_runtime_settings_app import (
    ConsoleRuntimeSettingsMutationApplication,
    ConsoleRuntimeSettingsReadApplication,
)
from app.console.application.runtime.console_turn_limits_app import (
    read_turn_limits,
    update_turn_limits,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.cli.console_cli_schema import (
    CliQuotasResponse,
    CliSettingsResponse,
    UpdateCliEnabledRequest,
    UpdateCliPathRequest,
)
from app.console.schema.runtime.console_runtime_schema import (
    ConsoleRuntimeSettingsResponse,
    ConsoleTurnLimitsResponse,
    UpdateConsoleRuntimeSettingsRequest,
    UpdateConsoleTurnLimitsRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.oauth_http_utils import resolve_public_origin
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.redis.redis_store import RedisCacheStore

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-cli"],
    route_class=DishkaRoute,
)


@router.get(
    "/cli/quotas",
    response_model=CliQuotasResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_cli_quotas_route(
    request: Request,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
    cache_store: FromDishka[RedisCacheStore],
) -> CliQuotasResponse:
    """Read CLI account quotas via heterarchy-runner without altering configuration."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleCliQuotasApplication(
        session=session,
        runner_calling=runner_calling,
        cache_store=cache_store,
    ).read_quotas()
    return result


@router.get(
    "/cli",
    response_model=CliSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_cli_settings_route(
    request: Request,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    cache_store: FromDishka[RedisCacheStore],
) -> CliSettingsResponse:
    """Detect CLI executables via Runner and sync active config with Orchestration."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleCliSettingsApplication(
        session=session,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
        cache_store=cache_store,
    ).read_settings()
    return result


@router.post(
    "/cli/path",
    response_model=CliSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_cli_path_route(
    payload: UpdateCliPathRequest,
    request: Request,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    cache_store: FromDishka[RedisCacheStore],
) -> CliSettingsResponse:
    """Validate, persist, sync to Runner, and sync Orchestration for a CLI path update."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleCliSettingsApplication(
        session=session,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
        cache_store=cache_store,
    ).update_path(payload=payload)
    return result


@router.post(
    "/cli/enabled",
    response_model=CliSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_cli_enabled_route(
    payload: UpdateCliEnabledRequest,
    request: Request,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    cache_store: FromDishka[RedisCacheStore],
) -> CliSettingsResponse:
    """Persist a CLI tool enabled flag, invalidate CLI cache, and sync Orchestration."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleCliSettingsApplication(
        session=session,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
        cache_store=cache_store,
    ).update_enabled(payload=payload)
    return result


@router.get(
    "/runtime-settings",
    response_model=ConsoleRuntimeSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_runtime_settings_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> ConsoleRuntimeSettingsResponse:
    """Read unified Console runtime public domain, remote MCP, and build-root settings."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleRuntimeSettingsReadApplication(
        session=session,
    ).read_settings(gateway_origin=resolve_public_origin(request=request))
    return result


@router.put(
    "/runtime-settings",
    response_model=ConsoleRuntimeSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_runtime_settings_route(
    payload: UpdateConsoleRuntimeSettingsRequest,
    request: Request,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    cache_store: FromDishka[RedisCacheStore],
) -> ConsoleRuntimeSettingsResponse:
    """Validate, persist, and propagate Console runtime public domain and build-root settings."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleRuntimeSettingsMutationApplication(
        session=session,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
        cache_store=cache_store,
    ).update_settings(
        payload=payload,
        gateway_origin=resolve_public_origin(request=request),
    )
    return result


@router.get(
    "/turn-limits",
    response_model=ConsoleTurnLimitsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_turn_limits_route(
    request: Request,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ConsoleTurnLimitsResponse:
    """Read the operator turn limits in force from Orchestration."""
    ensure_local_cli_chat_request(request=request)
    result = await read_turn_limits(orchestration_calling=orchestration_calling)
    return result


@router.put(
    "/turn-limits",
    response_model=ConsoleTurnLimitsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_turn_limits_route(
    payload: UpdateConsoleTurnLimitsRequest,
    request: Request,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ConsoleTurnLimitsResponse:
    """Change the operator turn limits in Orchestration."""
    ensure_local_cli_chat_request(request=request)
    result = await update_turn_limits(
        payload=payload,
        orchestration_calling=orchestration_calling,
    )
    return result
