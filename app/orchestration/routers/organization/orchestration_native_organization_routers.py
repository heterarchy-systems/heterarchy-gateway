"""Typed HTTP entrypoints for native Organizations that need no project or Workspace."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
    OrganizationTeamCreateRequest,
    OrganizationTeamMemberAddRequest,
    OrganizationTeamMemberRemoveRequest,
    OrganizationTeamRetireRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationCreateResponse,
    OrganizationLedgerResponse,
    OrganizationListResponse,
    OrganizationTeamMutationResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/organizations",
    tags=["orchestration-native-organization"],
    route_class=DishkaRoute,
)


@router.get(
    "",
    response_model=OrganizationListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_organizations_route(
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationListResponse | OrchestrationBackendErrorResponse:
    """List native Organizations from Orchestration."""
    outcome = await OrganizationNativeApplication(calling=calling).list_organizations()
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationListResponse,
    )
    return result


@router.post(
    "",
    response_model=OrganizationCreateResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def create_organization_route(
    payload: OrganizationCreateRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationCreateResponse | OrchestrationBackendErrorResponse:
    """Create or replay one native Organization by requestId."""
    outcome = await OrganizationNativeApplication(calling=calling).create_organization(
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationCreateResponse,
    )
    return result


@router.get(
    "/{organization_id}/ledger",
    response_model=OrganizationLedgerResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_ledger_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationLedgerResponse | OrchestrationBackendErrorResponse:
    """Read one native Organization with capacity usage and every Team."""
    outcome = await OrganizationNativeApplication(calling=calling).fetch_ledger(
        organization_id=organization_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationLedgerResponse,
    )
    return result


@router.post(
    "/{organization_id}/teams",
    response_model=OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def create_organization_team_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationTeamCreateRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse:
    """Form or replay one native Organization Team by requestId."""
    outcome = await OrganizationNativeApplication(calling=calling).create_team(
        organization_id=organization_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationTeamMutationResponse,
    )
    return result


@router.post(
    "/{organization_id}/teams/{team_id}/members/add",
    response_model=OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def add_organization_team_member_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationTeamMemberAddRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse:
    """Add or replay one Team member against an exact Team revision."""
    outcome = await OrganizationNativeApplication(calling=calling).add_team_member(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationTeamMutationResponse,
    )
    return result


@router.post(
    "/{organization_id}/teams/{team_id}/members/remove",
    response_model=OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def remove_organization_team_member_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationTeamMemberRemoveRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse:
    """Remove or replay one joined Team member against an exact Team revision."""
    outcome = await OrganizationNativeApplication(calling=calling).remove_team_member(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationTeamMutationResponse,
    )
    return result


@router.post(
    "/{organization_id}/teams/{team_id}/retire",
    response_model=OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def retire_organization_team_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationTeamRetireRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationTeamMutationResponse | OrchestrationBackendErrorResponse:
    """Retire or replay one exact native Organization Team revision."""
    outcome = await OrganizationNativeApplication(calling=calling).retire_team(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationTeamMutationResponse,
    )
    return result
