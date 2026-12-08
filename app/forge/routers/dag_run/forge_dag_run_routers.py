"""Typed Forge HTTP entry points for DAG-run workspace and settlement operations."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, status
from fastapi import Response as FastAPIResponse

from app.forge.application.forge_dag_run_app import (
    ForgeDagRunSettlementApplication,
    ForgeDagRunWorkspaceApplication,
)
from app.forge.exceptions.forge_exceptions import FORGE_ERROR_RESPONSES, ForgeFailureEnvelope
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberCaptureCommandRequest,
    ForgeDagRunMemberCaptureResponse,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergeCommandRequest,
    ForgeDagRunConvergeResponse,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettleCommandRequest,
    ForgeDagRunSettlementGetCommandRequest,
    ForgeDagRunSettlementGetResponse,
    ForgeDagRunSettleResponse,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeCommandRequest,
    ForgeDagRunPurgeResponse,
    ForgeDagRunWorkspaceGetCommandRequest,
    ForgeDagRunWorkspaceGetResponse,
    ForgeDagRunWorkspaceProvisionCommandRequest,
    ForgeDagRunWorkspaceProvisionResponse,
)
from app.forge.utils.forge_route_utils import forge_http_response
from app.shared.api_calling_box.forge_calling import ForgeCalling

router = APIRouter(tags=["forge-dag-run"], route_class=DishkaRoute)


@router.post(
    "/dag-runs/workspaces/provision",
    response_model=ForgeDagRunWorkspaceProvisionResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def provision_dag_run_workspace_route(
    request: ForgeDagRunWorkspaceProvisionCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunWorkspaceProvisionResponse | ForgeFailureEnvelope:
    """Provision one isolated DAG-run member workspace."""
    outcome = await ForgeDagRunWorkspaceApplication(calling=forge_calling).provision_workspace(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunWorkspaceProvisionResponse,
    )
    return result


@router.post(
    "/dag-runs/workspaces/inspect",
    response_model=ForgeDagRunWorkspaceGetResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def inspect_dag_run_workspace_route(
    request: ForgeDagRunWorkspaceGetCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunWorkspaceGetResponse | ForgeFailureEnvelope:
    """Inspect one provisioned DAG-run member workspace."""
    outcome = await ForgeDagRunWorkspaceApplication(calling=forge_calling).fetch_workspace(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunWorkspaceGetResponse,
    )
    return result


@router.post(
    "/dag-runs/members/capture",
    response_model=ForgeDagRunMemberCaptureResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def capture_dag_run_member_route(
    request: ForgeDagRunMemberCaptureCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunMemberCaptureResponse | ForgeFailureEnvelope:
    """Capture a completed member workspace snapshot."""
    outcome = await ForgeDagRunWorkspaceApplication(calling=forge_calling).capture_member(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunMemberCaptureResponse,
    )
    return result


@router.post(
    "/dag-runs/converge",
    response_model=ForgeDagRunConvergeResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def converge_dag_run_route(
    request: ForgeDagRunConvergeCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunConvergeResponse | ForgeFailureEnvelope:
    """Converge captured DAG-run member outputs."""
    outcome = await ForgeDagRunSettlementApplication(calling=forge_calling).converge(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunConvergeResponse,
    )
    return result


@router.post(
    "/dag-runs/settle",
    response_model=ForgeDagRunSettleResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def settle_dag_run_route(
    request: ForgeDagRunSettleCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunSettleResponse | ForgeFailureEnvelope:
    """Settle a converged DAG run."""
    outcome = await ForgeDagRunSettlementApplication(calling=forge_calling).settle(request=request)
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunSettleResponse,
    )
    return result


@router.post(
    "/dag-runs/settlements/inspect",
    response_model=ForgeDagRunSettlementGetResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def fetch_dag_run_settlement_route(
    request: ForgeDagRunSettlementGetCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunSettlementGetResponse | ForgeFailureEnvelope:
    """Read durable DAG-run settlement and outbox state."""
    outcome = await ForgeDagRunSettlementApplication(calling=forge_calling).fetch_settlement(
        request=request
    )
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunSettlementGetResponse,
    )
    return result


@router.post(
    "/dag-runs/purge",
    response_model=ForgeDagRunPurgeResponse | ForgeFailureEnvelope,
    status_code=status.HTTP_200_OK,
    responses=FORGE_ERROR_RESPONSES,
)
async def purge_dag_run_route(
    request: ForgeDagRunPurgeCommandRequest,
    response: FastAPIResponse,
    forge_calling: FromDishka[ForgeCalling],
) -> ForgeDagRunPurgeResponse | ForgeFailureEnvelope:
    """Purge ephemeral DAG-run workspace projections."""
    outcome = await ForgeDagRunWorkspaceApplication(calling=forge_calling).purge(request=request)
    result = forge_http_response(
        outcome=outcome,
        request_id=request.request_id,
        response=response,
        success_model=ForgeDagRunPurgeResponse,
    )
    return result
