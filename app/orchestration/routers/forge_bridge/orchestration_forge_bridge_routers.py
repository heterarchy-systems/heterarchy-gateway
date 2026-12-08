"""Typed HTTP entry points for East-West Forge bridge operations."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.forge_bridge_app import ForgeBridgeApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.forge_bridge.orchestration_forge_bridge_schema import (
    ForgeConvergeDagRunRequest,
    ForgeConvergeDagRunResponse,
    ForgeSettleDagRunRequest,
    ForgeSettleDagRunResponse,
    SyncAutonomyOutboxRequest,
    SyncAutonomyOutboxResponse,
)
from app.orchestration.schema.types.dag_run_types import NonNilDagRunUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/workspaces",
    tags=["orchestration-forge-bridge"],
    route_class=DishkaRoute,
)


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/forge-converge",
    response_model=ForgeConvergeDagRunResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def forge_converge_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: ForgeConvergeDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ForgeConvergeDagRunResponse | OrchestrationBackendErrorResponse:
    """Forward one DAG-run candidate convergence request.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        dag_run_id: DAG-run identity selected by the URL path.
        payload: Strict caller convergence request.
        response: HTTP response whose status follows Orchestration.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed convergence receipt or Orchestration error response.
    """
    outcome = await ForgeBridgeApplication(calling=calling).forge_converge_dag_run(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ForgeConvergeDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/forge-settle",
    response_model=ForgeSettleDagRunResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def forge_settle_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: ForgeSettleDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ForgeSettleDagRunResponse | OrchestrationBackendErrorResponse:
    """Forward one gate-checked Forge DAG-run settlement request.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        dag_run_id: DAG-run identity selected by the URL path.
        payload: Strict caller settlement request.
        response: HTTP response whose status follows Orchestration.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed settlement receipt or Orchestration error response.
    """
    outcome = await ForgeBridgeApplication(calling=calling).forge_settle_dag_run(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ForgeSettleDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/autonomy-outbox/sync",
    response_model=SyncAutonomyOutboxResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def sync_autonomy_outbox_route(
    workspace_id: NonNilDagRunUUID,
    payload: SyncAutonomyOutboxRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> SyncAutonomyOutboxResponse | OrchestrationBackendErrorResponse:
    """Forward one bounded autonomy outbox reconciliation page.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        payload: Strict migration cursor and bounded page request.
        response: HTTP response whose status follows Orchestration.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed sync summary or Orchestration error response.
    """
    outcome = await ForgeBridgeApplication(calling=calling).sync_autonomy_outbox(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=SyncAutonomyOutboxResponse,
        workspace_id=workspace_id,
    )
    return result
