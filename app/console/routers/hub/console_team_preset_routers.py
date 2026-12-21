"""HTTP route entry points for Console Team Profile Presets."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.organization.console_team_preset_app import (
    apply_team_preset,
    delete_team_preset_and_list,
    list_team_presets_response,
    upsert_team_preset_from_request,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.hub.console_team_preset_schema import (
    ApplyTeamPresetRequest,
    ApplyTeamPresetResponse,
    TeamPresetsResponse,
    UpsertTeamPresetRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-hub"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/team-presets",
    response_model=TeamPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_team_presets_route(
    session: FromDishka[AsyncSession],
) -> TeamPresetsResponse:
    """List persisted declarative Team Profile Presets."""
    return await list_team_presets_response(session=session)


@router.post(
    "/team-presets",
    response_model=TeamPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_team_preset_route(
    payload: UpsertTeamPresetRequest,
    session: FromDishka[AsyncSession],
) -> TeamPresetsResponse:
    """Create or update a declarative Team Profile Preset."""
    return await upsert_team_preset_from_request(session=session, payload=payload)


@router.delete(
    "/team-presets/{preset_id}",
    response_model=TeamPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_team_preset_route(
    preset_id: str,
    session: FromDishka[AsyncSession],
) -> TeamPresetsResponse:
    """Delete a Team Profile Preset by identifier slug."""
    return await delete_team_preset_and_list(session=session, preset_id=preset_id)


@router.post(
    "/team-presets/{preset_id}/apply",
    response_model=ApplyTeamPresetResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def apply_team_preset_route(
    preset_id: str,
    payload: ApplyTeamPresetRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ApplyTeamPresetResponse:
    """Provision or reuse Agent Profiles and deploy a Team Profile Preset into an Organization."""
    return await apply_team_preset(
        session=session,
        preset_id=preset_id,
        payload=payload,
        orchestration_calling=orchestration_calling,
    )
