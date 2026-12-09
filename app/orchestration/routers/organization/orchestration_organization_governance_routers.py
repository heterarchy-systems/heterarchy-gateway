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
    OrganizationOwnerDecisionResolveRequest,
    OrganizationRecallOpenRequest,
    OrganizationSuccessorAdvanceRequest,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationOwnerDecisionResolveResponse,
    OrganizationSuccessorAdvanceResponse,
    OrganizationSuccessorSelectionReadResponse,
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
    """Read Team leadership, governance and succession state, and the newest summaries."""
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


@router.get(
    "/successor-selections/{selection_id}",
    response_model=OrganizationSuccessorSelectionReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_team_successor_selection_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    selection_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationSuccessorSelectionReadResponse | OrchestrationBackendErrorResponse:
    """Read one successor selection with its snapshot, statements, judgments and turns."""
    outcome = await OrganizationGovernanceApplication(calling=calling).fetch_successor_selection(
        organization_id=organization_id,
        team_id=team_id,
        selection_id=selection_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationSuccessorSelectionReadResponse,
    )
    return result


@router.post(
    "/successor-selections/advance",
    response_model=OrganizationSuccessorAdvanceResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def advance_organization_team_successor_selection_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationSuccessorAdvanceRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationSuccessorAdvanceResponse | OrchestrationBackendErrorResponse:
    """Run the successor selection steps that are due for the Team now."""
    outcome = await OrganizationGovernanceApplication(calling=calling).advance_successor_selection(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationSuccessorAdvanceResponse,
    )
    return result


@router.post(
    "/owner-decisions/{decision_id}/resolve",
    response_model=OrganizationOwnerDecisionResolveResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def resolve_organization_team_owner_decision_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    decision_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationOwnerDecisionResolveRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationOwnerDecisionResolveResponse | OrchestrationBackendErrorResponse:
    """Resolve or replay resolving one OPEN owner decision by requestId."""
    outcome = await OrganizationGovernanceApplication(calling=calling).resolve_owner_decision(
        organization_id=organization_id,
        team_id=team_id,
        decision_id=decision_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationOwnerDecisionResolveResponse,
    )
    return result
