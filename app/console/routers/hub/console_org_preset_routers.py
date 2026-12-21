"""HTTP route entry points for Console Organization Blueprint Presets."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.organization.console_org_preset_app import (
    apply_organization_preset,
    delete_organization_preset_and_list,
    list_organization_presets_response,
    upsert_organization_preset_from_request,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.hub.console_org_preset_schema import (
    ApplyOrganizationPresetRequest,
    ApplyOrganizationPresetResponse,
    OrganizationPresetsResponse,
    UpsertOrganizationPresetRequest,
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
    "/organization-presets",
    response_model=OrganizationPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_organization_presets_route(
    session: FromDishka[AsyncSession],
) -> OrganizationPresetsResponse:
    """List persisted declarative Organization Blueprint Presets."""
    return await list_organization_presets_response(session=session)


@router.post(
    "/organization-presets",
    response_model=OrganizationPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_organization_preset_route(
    payload: UpsertOrganizationPresetRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationPresetsResponse:
    """Create or update a declarative Organization Blueprint Preset."""
    return await upsert_organization_preset_from_request(session=session, payload=payload)


@router.delete(
    "/organization-presets/{preset_id}",
    response_model=OrganizationPresetsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_organization_preset_route(
    preset_id: str,
    session: FromDishka[AsyncSession],
) -> OrganizationPresetsResponse:
    """Delete an Organization Blueprint Preset by identifier slug."""
    return await delete_organization_preset_and_list(session=session, preset_id=preset_id)


@router.post(
    "/organization-presets/{preset_id}/apply",
    response_model=ApplyOrganizationPresetResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def apply_organization_preset_route(
    preset_id: str,
    payload: ApplyOrganizationPresetRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ApplyOrganizationPresetResponse:
    """Provision or reconfigure an entire Organization (CEO + Teams) from a saved preset."""
    return await apply_organization_preset(
        session=session,
        preset_id=preset_id,
        payload=payload,
        orchestration_calling=orchestration_calling,
    )
