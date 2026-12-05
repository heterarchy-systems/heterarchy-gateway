"""HTTP route entry points for Console Broker topology settings and live probes."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_broker_app import ConsoleBrokerApplication
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.broker.console_broker_schema import (
    BrokerSettingsResponse,
    UpdateBrokerSettingsRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-broker"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/broker",
    response_model=BrokerSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_broker_settings_route(
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    cache_store: FromDishka[RedisCacheStore],
) -> BrokerSettingsResponse:
    """Load persisted Broker settings and probe active topology nodes."""
    result = await ConsoleBrokerApplication(
        session=session,
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=runtime_settings.broker_probe_loopback_host,
        cache_store=cache_store,
    ).read_settings()
    return result


@router.post(
    "/broker",
    response_model=BrokerSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_broker_settings_route(
    payload: UpdateBrokerSettingsRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    cache_store: FromDishka[RedisCacheStore],
) -> BrokerSettingsResponse:
    """Validate, persist, forward, and probe a Broker topology update."""
    result = await ConsoleBrokerApplication(
        session=session,
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=runtime_settings.broker_probe_loopback_host,
        cache_store=cache_store,
    ).update_settings(payload=payload)
    return result


@router.post(
    "/broker/probe",
    response_model=BrokerSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def probe_broker_settings_route(
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    cache_store: FromDishka[RedisCacheStore],
) -> BrokerSettingsResponse:
    """Probe the current persisted Broker topology and record the probe timestamp."""
    result = await ConsoleBrokerApplication(
        session=session,
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=runtime_settings.broker_probe_loopback_host,
        cache_store=cache_store,
    ).probe_settings()
    return result


@router.post(
    "/broker/recover-owner",
    response_model=BrokerSettingsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def recover_broker_owner_route(
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    cache_store: FromDishka[RedisCacheStore],
) -> BrokerSettingsResponse:
    """Trigger Orchestration Broker owner authority resynchronization and probe health."""
    result = await ConsoleBrokerApplication(
        session=session,
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=runtime_settings.broker_probe_loopback_host,
        cache_store=cache_store,
    ).recover_owner()
    return result
