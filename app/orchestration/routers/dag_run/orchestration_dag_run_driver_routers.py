"""Typed HTTP entrypoints for autonomous DAG-run driver launch, pause, and resume."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.dag_run.dag_run_driver_app import DagRunDriverApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_control_schema import (
    DagRunDriverControlResponse,
    PauseAutonomousDagRunRequest,
    ResumeAutonomousDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
    LaunchAutonomousDagRunResponse,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
    merge_response_models,
)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/dag-runs",
    tags=["orchestration-dag-run-driver"],
    route_class=DishkaRoute,
)

_LAUNCH_RUN_RESPONSES: ResponseModels = merge_response_models(
    build_idempotent_replay_responses(
        model=LaunchAutonomousDagRunResponse,
    ),
    build_response_models(
        definitions=(
            ResponseModelDefinition(
                status_code=status.HTTP_202_ACCEPTED,
                model=LaunchAutonomousDagRunResponse,
            ),
            ResponseModelDefinition(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                model=OrchestrationBackendErrorResponse,
            ),
        )
    ),
)

_RESUME_RUN_RESPONSES: ResponseModels = merge_response_models(
    ORCHESTRATION_ERROR_RESPONSES,
    build_response_models(
        definitions=(
            ResponseModelDefinition(
                status_code=status.HTTP_202_ACCEPTED,
                model=DagRunDriverControlResponse,
            ),
        )
    ),
)


@router.post(
    "/launch",
    response_model=LaunchAutonomousDagRunResponse | OrchestrationBackendErrorResponse,
    responses=_LAUNCH_RUN_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def launch_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    payload: LaunchAutonomousDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
    runner_calling: FromDishka[RunnerCalling],
) -> LaunchAutonomousDagRunResponse | OrchestrationBackendErrorResponse:
    """Launch or replay an autonomous backend-driven DAG run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        payload: Strict autonomous DAG-run launch command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for R2 MCP catalog resolution.
        runner_calling: Pooled heterarchy-runner caller for best-effort MCP sync.
    Return:
        Typed launch response or backend rejection.
    """
    outcome = await DagRunDriverApplication(calling=calling).launch_dag_run(
        workspace_id=workspace_id,
        request=payload,
        database=database,
        runner_calling=runner_calling,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=LaunchAutonomousDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{dag_run_id}/pause",
    response_model=DagRunDriverControlResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def pause_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    payload: PauseAutonomousDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunDriverControlResponse | OrchestrationBackendErrorResponse:
    """Pause an active autonomous DAG-run driver without aborting the run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        payload: Strict autonomous pause command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed control response or backend rejection.
    """
    outcome = await DagRunDriverApplication(calling=calling).pause_dag_run(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunDriverControlResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{dag_run_id}/resume",
    response_model=DagRunDriverControlResponse | OrchestrationBackendErrorResponse,
    responses=_RESUME_RUN_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def resume_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    payload: ResumeAutonomousDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
) -> DagRunDriverControlResponse | OrchestrationBackendErrorResponse:
    """Resume a paused or idle active autonomous DAG run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        payload: Strict autonomous resume command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for clearing parked occurrences.
    Return:
        Typed control response or backend rejection.
    """
    outcome = await DagRunDriverApplication(calling=calling).resume_dag_run(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
        database=database,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunDriverControlResponse,
        workspace_id=workspace_id,
    )
    return result
