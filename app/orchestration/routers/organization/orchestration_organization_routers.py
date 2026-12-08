"""Typed HTTP entrypoints for Orchestration Teams, Leadership, and WorkCredit scores."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status

from app.orchestration.application.organization.organization_leadership_app import (
    OrganizationLeadershipApplication,
)
from app.orchestration.application.organization.organization_team_app import (
    OrganizationTeamApplication,
)
from app.orchestration.application.organization.organization_work_credit_app import (
    OrganizationWorkCreditApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_leadership_schema import (
    LeadershipViewResponse,
    OperatorLeadershipMutationResponse,
    OperatorLeadershipScopeRequest,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamMutationResponse,
    TeamPageResponse,
    TeamRetireRequest,
)
from app.orchestration.schema.organization.orchestration_work_credit_schema import (
    WorkCreditScoreSnapshotResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.organization_filter import (
    LeadershipViewFilter,
    TeamListFilter,
    TeamMemberListFilter,
    WorkCreditScoresFilter,
    WorkCreditTeamScoresFilter,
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


@router.post(
    "/teams/{team_id}/retire",
    response_model=TeamMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def retire_team_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: TeamRetireRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> TeamMutationResponse | OrchestrationBackendErrorResponse:
    """Retire one exact Team revision through the operator-authorized route."""
    outcome = await OrganizationTeamApplication(calling=calling).retire_team(
        workspace_id=workspace_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=TeamMutationResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/leadership",
    response_model=LeadershipViewResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_leadership_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    filters: Annotated[LeadershipViewFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> LeadershipViewResponse | OrchestrationBackendErrorResponse:
    """Read one scoped Leadership projection and bounded review history page."""
    query = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationLeadershipApplication(calling=calling).fetch_leadership(
        workspace_id=workspace_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=LeadershipViewResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/leadership/failover",
    response_model=OperatorLeadershipMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def failover_leadership_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    payload: OperatorLeadershipScopeRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OperatorLeadershipMutationResponse | OrchestrationBackendErrorResponse:
    """Mark one Leadership scope FailoverRequired under operator authority."""
    outcome = await OrganizationLeadershipApplication(calling=calling).failover_leadership(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OperatorLeadershipMutationResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/leadership/vacate",
    response_model=OperatorLeadershipMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def vacate_leadership_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    payload: OperatorLeadershipScopeRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OperatorLeadershipMutationResponse | OrchestrationBackendErrorResponse:
    """Transition one FailoverRequired Leadership scope to Vacant under operator authority."""
    outcome = await OrganizationLeadershipApplication(calling=calling).vacate_leadership(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OperatorLeadershipMutationResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/work-credits/scores",
    response_model=WorkCreditScoreSnapshotResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_work_credit_scores_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    filters: Annotated[WorkCreditScoresFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> WorkCreditScoreSnapshotResponse | OrchestrationBackendErrorResponse:
    """Read the Workspace-wide WorkCredit score snapshot."""
    query = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationWorkCreditApplication(calling=calling).fetch_workspace_scores(
        workspace_id=workspace_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=WorkCreditScoreSnapshotResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/work-credits/team-scores",
    response_model=WorkCreditScoreSnapshotResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_work_credit_team_scores_route(
    workspace_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    filters: Annotated[WorkCreditTeamScoresFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> WorkCreditScoreSnapshotResponse | OrchestrationBackendErrorResponse:
    """Read the Team-scoped WorkCredit score snapshot."""
    query = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationWorkCreditApplication(calling=calling).fetch_team_scores(
        workspace_id=workspace_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=WorkCreditScoreSnapshotResponse,
        workspace_id=workspace_id,
    )
    return result
