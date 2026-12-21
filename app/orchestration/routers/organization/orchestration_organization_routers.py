"""Typed HTTP entrypoints for Orchestration Teams."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status

from app.orchestration.application.organization.organization_team_app import (
    OrganizationTeamApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamPageResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.organization_filter import (
    TeamListFilter,
    TeamMemberListFilter,
)
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/workspaces/{workspace_id}",
    tags=["orchestration-organization"],
    route_class=DishkaRoute,
)


@router.get(
    "/teams",
    response_model=TeamPageResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_teams_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    filters: Annotated[TeamListFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> TeamPageResponse | OrchestrationBackendErrorResponse:
    """List bounded Workspace Teams from Orchestration."""
    query = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationTeamApplication(calling=calling).list_teams(
        workspace_id=workspace_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=TeamPageResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/teams/{team_id}/members",
    response_model=TeamMemberPageResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_team_members_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    filters: Annotated[TeamMemberListFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> TeamMemberPageResponse | OrchestrationBackendErrorResponse:
    """List bounded durable memberships for one Workspace Team."""
    query = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationTeamApplication(calling=calling).list_team_members(
        workspace_id=workspace_id,
        team_id=team_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=TeamMemberPageResponse,
        workspace_id=workspace_id,
    )
    return result
