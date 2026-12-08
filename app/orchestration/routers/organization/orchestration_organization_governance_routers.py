"""Typed HTTP entrypoints for native Organization Team governance (recall and succession)."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.organization.organization_governance_app import (
    OrganizationGovernanceApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_request_schema import (
    OrganizationMotionBallotRecordRequest,
    OrganizationMotionCloseRequest,
    OrganizationRecallOpenRequest,
    OrganizationSuccessorElectionOpenRequest,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/organizations/{organization_id}/teams/{team_id}/governance",
    tags=["orchestration-native-organization-governance"],
    route_class=DishkaRoute,
)


@router.get(
    "",
    response_model=OrganizationTeamGovernanceReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_team_governance_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationTeamGovernanceReadResponse | OrchestrationBackendErrorResponse:
    """Read Team leadership, governance state and the newest motion summaries."""
    outcome = await OrganizationGovernanceApplication(calling=calling).fetch_governance(
        organization_id=organization_id,
        team_id=team_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationTeamGovernanceReadResponse,
    )
    return result


@router.post(
    "/recalls/open",
    response_model=OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def open_organization_team_recall_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationRecallOpenRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse:
    """Open or replay a recall motion against the Team Leader by requestId."""
    outcome = await OrganizationGovernanceApplication(calling=calling).open_recall(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationGovernanceMutationResponse,
    )
    return result


@router.post(
    "/successor-elections/open",
    response_model=OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def open_organization_team_successor_election_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationSuccessorElectionOpenRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse:
    """Open or replay a single-nominee successor election by requestId."""
    outcome = await OrganizationGovernanceApplication(calling=calling).open_successor_election(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationGovernanceMutationResponse,
    )
    return result


@router.get(
    "/motions/{motion_id}",
    response_model=OrganizationMotionReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_team_motion_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    motion_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMotionReadResponse | OrchestrationBackendErrorResponse:
    """Read one motion with its frozen roster, ballots and tally."""
    outcome = await OrganizationGovernanceApplication(calling=calling).fetch_motion(
        organization_id=organization_id,
        team_id=team_id,
        motion_id=motion_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMotionReadResponse,
    )
    return result


@router.post(
    "/motions/{motion_id}/ballots/record",
    response_model=OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def record_organization_team_motion_ballot_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    motion_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMotionBallotRecordRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse:
    """Record or replay one immutable ballot by requestId."""
    outcome = await OrganizationGovernanceApplication(calling=calling).record_ballot(
        organization_id=organization_id,
        team_id=team_id,
        motion_id=motion_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationGovernanceMutationResponse,
    )
    return result


@router.post(
    "/motions/{motion_id}/close",
    response_model=OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def close_organization_team_motion_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    motion_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMotionCloseRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationGovernanceMutationResponse | OrchestrationBackendErrorResponse:
    """Close or replay closing one motion by requestId."""
    outcome = await OrganizationGovernanceApplication(calling=calling).close_motion(
        organization_id=organization_id,
        team_id=team_id,
        motion_id=motion_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationGovernanceMutationResponse,
    )
    return result
