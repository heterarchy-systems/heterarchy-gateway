"""Typed Forge HTTP entry points for the cohesive feature area."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, status
from fastapi import Response as FastAPIResponse

from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.forge_writer_lease_app import ForgeWriterLeaseApplication
from app.forge.exceptions.forge_exceptions import FORGE_ERROR_RESPONSES, ForgeFailureEnvelope
from app.forge.schema.activity.forge_activity_schema import (
    ForgeActivityListRequest,
    ForgeActivityListResponse,
)
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListRequest,
    ForgeLocationListResponse,
)
from app.forge.schema.workspace.forge_workspace_schema import (
    ForgeWorkspaceListRequest,
    ForgeWorkspaceListResponse,
    ForgeWorkspaceScopeSnapshotRequest,
)
from app.forge.schema.writer_lease.forge_writer_lease_schema import (
    ForgeWriterLeaseGetRequest,
    ForgeWriterLeaseGetResponse,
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
    "/workspaces/list",
    response_model=ForgeWorkspaceListResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def list_workspaces_route(
    request: ForgeWorkspaceListRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeWorkspaceListResponse | ForgeFailureEnvelope:
    """List Workspaces discovered beneath one Location revision."""
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_workspaces(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeWorkspaceListResponse,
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


@router.post(
    "/activities/list",
    response_model=ForgeActivityListResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def list_activities_route(
    request: ForgeActivityListRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeActivityListResponse | ForgeFailureEnvelope:
    """List bounded Activity projections for one Workspace locator."""
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_activities(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeActivityListResponse,
    )
    return result


@router.post(
    "/writer-leases/get",
    response_model=ForgeWriterLeaseGetResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def read_writer_lease_route(
    request: ForgeWriterLeaseGetRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeWriterLeaseGetResponse | ForgeFailureEnvelope:
    """Read one exact Source Writer Lease by identity and expected revision."""
    outcome = await ForgeWriterLeaseApplication(forge_calling=forge_calling).read_writer_lease(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeWriterLeaseGetResponse,
    )
    return result
