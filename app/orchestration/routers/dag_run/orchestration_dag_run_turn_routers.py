"""Typed HTTP routes for Orchestration DAG-run member turn operations."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.dag_run.dag_run_turn_app import DagRunTurnApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DagRunModelSwitchResponse,
    DispatchDagRunTurnRequest,
    DispatchDagRunTurnResponse,
    SwitchDagRunMemberModelRequest,
)
from app.orchestration.schema.types.dag_run_types import NonNilDagRunUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

router = APIRouter(
    prefix="/workspaces",
    tags=["orchestration-dag-run-turn"],
    route_class=DishkaRoute,
)


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/turns/dispatch",
    response_model=DispatchDagRunTurnResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def dispatch_dag_run_turn_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    member_id: NonNilDagRunUUID,
    payload: DispatchDagRunTurnRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> DispatchDagRunTurnResponse | OrchestrationBackendErrorResponse:
    """Dispatch one member turn with the configured timeout floor.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        dag_run_id: DAG-run identity selected by the URL path.
        member_id: Member identity selected by the URL path.
        payload: Strict dispatch request and phase timeouts.
        response: FastAPI response whose status follows the source.
        calling: Request-scoped Orchestration caller.
        runtime_settings: Runtime timeout floor and shared-client bounds.
    Return:
        Typed dispatch receipt or backend error response.
    """
    outcome = await DagRunTurnApplication(orchestration_calling=calling).dispatch_turn(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        request=payload,
        timeout_floor_seconds=runtime_settings.http_timeout_seconds,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DispatchDagRunTurnResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/model-switch",
    response_model=DagRunModelSwitchResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def switch_dag_run_member_model_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    member_id: NonNilDagRunUUID,
    payload: SwitchDagRunMemberModelRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunModelSwitchResponse | OrchestrationBackendErrorResponse:
    """Switch a suspended member to one supported profile target.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        dag_run_id: DAG-run identity selected by the URL path.
        member_id: Member identity selected by the URL path.
        payload: Strict Profile rebind or preference update request.
        response: FastAPI response whose status follows the source.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed model-switch receipt or backend error response.
    """
    outcome = await DagRunTurnApplication(orchestration_calling=calling).switch_member_model(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunModelSwitchResponse,
        workspace_id=workspace_id,
    )
    return result
