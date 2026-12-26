"""HTTP route entry points for Organization/Team stop controls and CEO Executive Room."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.organization.console_org_ceo_room_app import (
    clear_ceo_room_messages,
    send_ceo_room_message,
)
from app.console.application.organization.console_org_ceo_room_context_app import read_ceo_room
from app.console.application.organization.console_org_ceo_room_stream_app import (
    ConsoleOrgCeoRoomStreamApplication,
)
from app.console.application.organization.console_org_control_app import (
    stop_organization,
    stop_organization_team,
)
from app.console.application.organization.console_org_delete_app import (
    hard_delete_organization,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.hub.console_org_control_schema import (
    CeoRoomResponse,
    ClearCeoChatMessagesResponse,
    DeleteOrganizationResponse,
    SendCeoChatMessageRequest,
    StopOrganizationRequest,
    StopOrganizationResponse,
    StopOrganizationTeamRequest,
    StopOrganizationTeamResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses

router = APIRouter(
    prefix="/diagnostics/console/organizations",
    tags=["console-hub"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.post(
    "/{organization_id}/teams/{team_id}/stop",
    response_model=StopOrganizationTeamResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def stop_organization_team_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: StopOrganizationTeamRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> StopOrganizationTeamResponse:
    """Abort all open DAG runs of one Organization Team and optionally pause its schedules."""
    return await stop_organization_team(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        team_id=team_id,
        pause_schedules=payload.pause_schedules,
    )


@router.post(
    "/{organization_id}/stop",
    response_model=StopOrganizationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def stop_organization_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: StopOrganizationRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> StopOrganizationResponse:
    """Abort all open DAG runs across an Organization and optionally pause all its schedules."""
    return await stop_organization(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        pause_schedules=payload.pause_schedules,
    )


@router.post(
    "/{organization_id}/delete",
    response_model=DeleteOrganizationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_organization_post_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteOrganizationResponse:
    """Hard-delete one Organization across Orchestration and Console (preserving profiles)."""
    result = await hard_delete_organization(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    return result


@router.delete(
    "/{organization_id}",
    response_model=DeleteOrganizationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_organization_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteOrganizationResponse:
    """Hard-delete one Organization across Orchestration and Console (preserving profiles)."""
    result = await hard_delete_organization(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    return result


@router.get(
    "/{organization_id}/ceo-room",
    response_model=CeoRoomResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_ceo_room_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> CeoRoomResponse:
    """Read CEO Orchestrator profile summary, aggregated report inbox, and 1:1 chat messages."""
    return await read_ceo_room(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )


@router.post(
    "/{organization_id}/ceo-room/messages",
    response_model=CeoRoomResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def send_ceo_room_message_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: SendCeoChatMessageRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> CeoRoomResponse:
    """Send an owner message to the Organization CEO Orchestrator in read-only mode."""
    return await send_ceo_room_message(
        session=session,
        orchestration_calling=orchestration_calling,
        runner_calling=runner_calling,
        runtime_settings=runtime_settings,
        organization_id=organization_id,
        payload=payload,
    )


@router.post(
    "/{organization_id}/ceo-room/messages/stream",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=build_sse_stream_responses(
        description="SSE stream of live CEO 1:1 chat events, MCP mounts, and final persisted room state.",
        error_responses=CONSOLE_ERROR_RESPONSES,
    ),
)
async def stream_ceo_room_message_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: SendCeoChatMessageRequest,
    database: FromDishka[ConsoleDatabase],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    runner_stream_calling: FromDishka[RunnerStreamCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> StreamingResponse:
    """Stream live Runner CLI events for a CEO 1:1 message over SSE and emit final CeoRoomResponse."""
    return await ConsoleOrgCeoRoomStreamApplication(
        database=database,
        orchestration_calling=orchestration_calling,
        runner_calling=runner_calling,
        runner_stream_calling=runner_stream_calling,
        runtime_settings=runtime_settings,
    ).stream_message(
        organization_id=organization_id,
        payload=payload,
    )


@router.delete(
    "/{organization_id}/ceo-room/messages",
    response_model=ClearCeoChatMessagesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def clear_ceo_room_messages_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    session: FromDishka[AsyncSession],
) -> ClearCeoChatMessagesResponse:
    """Clear all persisted 1:1 CEO Executive Chat messages for an Organization."""
    return await clear_ceo_room_messages(
        session=session,
        organization_id=organization_id,
    )
