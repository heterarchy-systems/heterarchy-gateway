"""Typed HTTP routes for Orchestration DAG-run structured event and convergence operations."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status

from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.dag_run.dag_run_event_app import (
    DagRunConvergenceApplication,
    DagRunEventApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import (
    AbortDagRunRequest,
    ConvergeDagRunRequest,
    ConvergeDagRunResponse,
    DagRunEventsPageResponse,
    PostDagRunEventRequest,
    PostDagRunEventResponse,
    SettleDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunSchema,
)
from app.orchestration.schema.types.dag_run_types import NonNilDagRunUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationErrorResponse
from app.shared.filter_module.orchestration_filter import DagRunEventsFilter
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/workspaces",
    tags=["orchestration-dag-run-event"],
    route_class=DishkaRoute,
)


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/events",
    response_model=(
        PostDagRunEventResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse
    ),
    status_code=status.HTTP_201_CREATED,
    responses=build_idempotent_replay_responses(model=PostDagRunEventResponse),
)
async def post_dag_run_event_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: PostDagRunEventRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> PostDagRunEventResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse:
    """Post or replay one structured event on a DAG run.

    Args:
        workspace_id: Workspace UUID selected by the public route.
        dag_run_id: DAG-run UUID selected by the public route.
        payload: Strictly validated structured event command.
        response: FastAPI response carrying source status.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed event result or declared Orchestration error.
    """
    outcome = await DagRunEventApplication(orchestration_calling=calling).post_event(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=PostDagRunEventResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/{workspace_id}/dag-runs/{dag_run_id}/events",
    response_model=(
        DagRunEventsPageResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse
    ),
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def read_dag_run_events_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    request: Request,
    filters: Annotated[DagRunEventsFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunEventsPageResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse:
    """Read a bounded incremental structured event page after a checked cursor.

    Args:
        workspace_id: Workspace UUID selected by the public route.
        dag_run_id: DAG-run UUID selected by the public route.
        request: Request carrying the original query multimap.
        filters: Parsed events cursor and limit.
        response: FastAPI response carrying source status.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed ordered events page or declared Orchestration error.
    """
    query = checked_query_filter(request=request, filters=filters)
    outcome = await DagRunEventApplication(orchestration_calling=calling).fetch_events_page(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        filters=query,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunEventsPageResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/converge",
    response_model=(
        ConvergeDagRunResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse
    ),
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def converge_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: ConvergeDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
) -> ConvergeDagRunResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse:
    """Record a converged candidate and validate its run response.

    Args:
        workspace_id: Workspace UUID selected by the public route.
        dag_run_id: DAG-run UUID selected by the public route.
        payload: Strictly validated convergence command.
        response: FastAPI response carrying source status.
        calling: Request-scoped Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for clearing parked occurrences.
    Return:
        Typed convergence response or declared Orchestration error.
    """
    outcome = await DagRunConvergenceApplication(orchestration_calling=calling).converge(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
        database=database,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ConvergeDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/settle",
    response_model=(
        ConvergeDagRunResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse
    ),
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def settle_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: SettleDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
) -> ConvergeDagRunResponse | OrchestrationBackendErrorResponse | OrchestrationErrorResponse:
    """Settle an already-staged candidate run.

    Args:
        workspace_id: Workspace UUID selected by the public route.
        dag_run_id: DAG-run UUID selected by the public route.
        payload: Strictly validated settlement request.
        response: FastAPI response carrying source status.
        calling: Request-scoped Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for clearing parked occurrences.
    Return:
        Typed settled run response or declared Orchestration error.
    """
    outcome = await DagRunConvergenceApplication(orchestration_calling=calling).settle(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
        database=database,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ConvergeDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/dag-runs/{dag_run_id}/abort",
    response_model=DagRunSchema | OrchestrationBackendErrorResponse | OrchestrationErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def abort_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    payload: AbortDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
) -> DagRunSchema | OrchestrationBackendErrorResponse | OrchestrationErrorResponse:
    """Abort a run with an explicit empty request body.

    Args:
        workspace_id: Workspace UUID selected by the public route.
        dag_run_id: DAG-run UUID selected by the public route.
        payload: Empty validated abort request.
        response: FastAPI response carrying source status.
        calling: Request-scoped Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for clearing parked occurrences.
    Return:
        Typed aborted run or declared Orchestration error.
    """
    outcome = await DagRunConvergenceApplication(orchestration_calling=calling).abort(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
        database=database,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunSchema,
        workspace_id=workspace_id,
    )
    return result
