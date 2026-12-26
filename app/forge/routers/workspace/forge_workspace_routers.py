"""Typed Forge HTTP entry points for the cohesive feature area."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, status
from fastapi import Response as FastAPIResponse

from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.exceptions.forge_exceptions import FORGE_ERROR_RESPONSES, ForgeFailureEnvelope
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListRequest,
    ForgeLocationListResponse,
)
from app.forge.schema.workspace.forge_workspace_schema import (
    ForgeWorkspaceListResponse,
    ForgeWorkspaceScopeSnapshotRequest,
)
from app.forge.utils.forge_route_utils import forge_http_response
from app.shared.api_calling_box.forge_calling import ForgeCalling

router = APIRouter(tags=["forge-workspace"], route_class=DishkaRoute)


@router.post(
    "/locations/list",
    response_model=ForgeLocationListResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def list_locations_route(
    request: ForgeLocationListRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeLocationListResponse | ForgeFailureEnvelope:
    """List registered Forge Locations."""
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_locations(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeLocationListResponse,
    )
    return result


@router.post(
    "/workspaces/scope-snapshot",
    response_model=ForgeWorkspaceListResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def read_workspace_scope_snapshot_route(
    request: ForgeWorkspaceScopeSnapshotRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeWorkspaceListResponse | ForgeFailureEnvelope:
    """List registered root and direct-child Workspaces without host-path metadata."""
    outcome = await ForgeInventoryApplication(
        forge_calling=forge_calling
    ).read_workspace_scope_snapshot(request=request)
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeWorkspaceListResponse,
    )
    return result
