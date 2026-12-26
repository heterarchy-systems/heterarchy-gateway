"""Typed HTTP entrypoints for Organization-level governance: replacing the Orchestrator."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.organization.organization_orchestrator_governance_app import (
    OrchestratorGovernanceApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_request_schema import (
    OrganizationGovernanceAdvanceRequest,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_governance_schema import (
    OrchestratorAdvanceResponse,
    OrchestratorGovernanceReadResponse,
    OrchestratorRecallOpenResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_request_schema import (
    OrchestratorDecisionResolveRequest,
    OrchestratorRecallOpenRequest,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorDecisionResolveResponse,
    OrchestratorSelectionReadResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/organizations/{organization_id}/governance",
    tags=["orchestration-native-organization-orchestrator-governance"],
    route_class=DishkaRoute,
)


@router.get(
    "",
    response_model=OrchestratorGovernanceReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_governance_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorGovernanceReadResponse | OrchestrationBackendErrorResponse:
    """Read the Orchestrator seat, the Team Leaders, what is open and the history."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).fetch_governance(
        organization_id=organization_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorGovernanceReadResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/motions/{motion_id}",
    response_model=OrchestratorMotionReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_orchestrator_motion_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    motion_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorMotionReadResponse | OrchestrationBackendErrorResponse:
    """Read one Orchestrator vote with every elector's opinion and ballot."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).fetch_motion(
        organization_id=organization_id,
        motion_id=motion_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorMotionReadResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/selections/{selection_id}",
    response_model=OrchestratorSelectionReadResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_organization_orchestrator_selection_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    selection_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorSelectionReadResponse | OrchestrationBackendErrorResponse:
    """Read one Orchestrator selection round with members, statements and turns."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).fetch_selection(
        organization_id=organization_id,
        selection_id=selection_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorSelectionReadResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/orchestrator-recall/open",
    response_model=OrchestratorRecallOpenResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def open_organization_orchestrator_recall_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: OrchestratorRecallOpenRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorRecallOpenResponse | OrchestrationBackendErrorResponse:
    """Open or replay the owner's request to replace the Orchestrator, by requestId."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).open_recall(
        organization_id=organization_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorRecallOpenResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/advance",
    response_model=OrchestratorAdvanceResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def advance_organization_governance_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationGovernanceAdvanceRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorAdvanceResponse | OrchestrationBackendErrorResponse:
    """Run the Organization-level governance steps that are due now."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).advance_governance(
        organization_id=organization_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorAdvanceResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/owner-decisions/{decision_id}/resolve",
    response_model=OrchestratorDecisionResolveResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def resolve_organization_owner_decision_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    decision_id: NonNilCanonicalOrganizationUUID,
    payload: OrchestratorDecisionResolveRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrchestratorDecisionResolveResponse | OrchestrationBackendErrorResponse:
    """Resolve or replay resolving one OPEN Organization-level owner decision by requestId."""
    outcome = await OrchestratorGovernanceApplication(calling=calling).resolve_decision(
        organization_id=organization_id,
        decision_id=decision_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrchestratorDecisionResolveResponse,
        workspace_id=None,
    )
    return result
