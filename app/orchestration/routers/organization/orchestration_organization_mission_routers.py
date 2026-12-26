"""Typed HTTP entrypoints for native Organization Team Missions (merit loop, slice 2)."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.organization.organization_mission_app import (
    OrganizationMissionApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_organization_mission_request_schema import (
    OrganizationMissionCandidateEvidenceRecordRequest,
    OrganizationMissionCandidateResponseRecordRequest,
    OrganizationMissionCloseRequest,
    OrganizationMissionCreateRequest,
    OrganizationMissionDispositionEvaluateRequest,
    OrganizationMissionDispositionReplanRequest,
    OrganizationMissionPlanPublishRequest,
    OrganizationMissionPlanStartRequest,
    OrganizationMissionSubmissionRecordRequest,
    OrganizationMissionVerdictRecordRequest,
)
from app.orchestration.schema.organization.orchestration_organization_mission_schema import (
    OrganizationMissionListResponse,
    OrganizationMissionMutationResponse,
    OrganizationMissionReadResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/organizations/{organization_id}/teams/{team_id}/missions",
    tags=["orchestration-native-organization-mission"],
    route_class=DishkaRoute,
)


@router.get(
    "",
    response_model=OrganizationMissionListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_organization_team_missions_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionListResponse | OrchestrationBackendErrorResponse:
    """List the newest Missions of one Team with its leadership state."""
    outcome = await OrganizationMissionApplication(calling=calling).list_missions(
        organization_id=organization_id,
        team_id=team_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionListResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/create",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def create_organization_team_mission_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionCreateRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Open or replay one Team Mission by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).create_mission(
        organization_id=organization_id,
        team_id=team_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/{mission_id}",
    response_model=OrganizationMissionReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_team_mission_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionReadResponse | OrchestrationBackendErrorResponse:
    """Read one Mission with its plan, facts, performance ledger and dispositions."""
    outcome = await OrganizationMissionApplication(calling=calling).fetch_mission(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionReadResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/close",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def close_organization_team_mission_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionCloseRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Close or replay closing one Mission by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).close_mission(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/plan/publish",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def publish_organization_team_mission_plan_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionPlanPublishRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Publish or replay the next evaluation plan version by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).publish_plan(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/plan/start",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def start_organization_team_mission_plan_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionPlanStartRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Start or replay starting the head evaluation plan version by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).start_plan(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/submissions/record",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def record_organization_team_mission_submission_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionSubmissionRecordRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Record or replay one obligation submission by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).record_submission(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/verdicts/record",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def record_organization_team_mission_verdict_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionVerdictRecordRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Record or replay one independent obligation verdict by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).record_verdict(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/candidates/{participation_id}/responses/record",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def record_organization_team_mission_candidate_response_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    participation_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionCandidateResponseRecordRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Record or replay one leadership candidate response by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).record_candidate_response(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        participation_id=participation_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/candidates/{participation_id}/evidence/record",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def record_organization_team_mission_candidate_evidence_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    participation_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionCandidateEvidenceRecordRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Append or replay one leadership candidate evidence row by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).record_candidate_evidence(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        participation_id=participation_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/dispositions/evaluate",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def evaluate_organization_team_mission_disposition_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionDispositionEvaluateRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Evaluate or replay evaluating the started plan by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).evaluate_disposition(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{mission_id}/dispositions/replan",
    response_model=OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def replan_organization_team_mission_disposition_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    team_id: NonNilCanonicalOrganizationUUID,
    mission_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationMissionDispositionReplanRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationMissionMutationResponse | OrchestrationBackendErrorResponse:
    """Record or replay a terminal REPLAN disposition by requestId."""
    outcome = await OrganizationMissionApplication(calling=calling).replan_disposition(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationMissionMutationResponse,
        workspace_id=None,
    )
    return result
