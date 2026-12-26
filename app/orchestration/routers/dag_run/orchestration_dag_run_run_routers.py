"""Typed HTTP entrypoints for Orchestration DAG-run operations."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.dag_run.usage.dag_run_usage_app import (
    DagRunUsageApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    AddDagRunMemberRequest,
    CreateDagRunRequest,
    CreateDagRunResponse,
    DagRunInspectionResponse,
    DagRunListResponse,
    DeleteDagRunResponse,
    ForgeCreateDagRunRequest,
    ForgeCreateDagRunResponse,
    KillDagRunMemberRequest,
    KillDagRunMemberResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunMemberSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_usage_schema import (
    DagRunUsageResponse,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import DagRunListFilter
from app.shared.types.http_types import ResponseModels
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/workspaces/{workspace_id}/dag-runs",
    tags=["orchestration-dag-run"],
    route_class=DishkaRoute,
)

_CREATE_RUN_RESPONSES: ResponseModels = build_idempotent_replay_responses(
    model=CreateDagRunResponse,
)
_FORGE_CREATE_RUN_RESPONSES: ResponseModels = build_idempotent_replay_responses(
    model=ForgeCreateDagRunResponse,
)


@router.post(
    "",
    response_model=CreateDagRunResponse | OrchestrationBackendErrorResponse,
    responses=_CREATE_RUN_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def create_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    payload: CreateDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> CreateDagRunResponse | OrchestrationBackendErrorResponse:
    """Create or replay one DAG run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        payload: Strict DAG-run command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed run result or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).create_dag_run(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=CreateDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/forge-create",
    response_model=ForgeCreateDagRunResponse | OrchestrationBackendErrorResponse,
    responses=_FORGE_CREATE_RUN_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def forge_create_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    payload: ForgeCreateDagRunRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ForgeCreateDagRunResponse | OrchestrationBackendErrorResponse:
    """Create or replay one DAG run from a Forge baseline member.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        payload: Strict Forge-backed DAG-run command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed run result or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).forge_create_dag_run(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ForgeCreateDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "",
    response_model=DagRunListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_dag_runs_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    request: Request,
    response: Response,
    filters: Annotated[DagRunListFilter, Depends()],
    calling: FromDishka[OrchestrationCalling],
) -> DagRunListResponse | OrchestrationBackendErrorResponse:
    """List bounded DAG runs in one Workspace.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        request: Incoming HTTP request used to reject unknown query keys.
        response: HTTP response carrying the original source status.
        filters: Optional list limit bound to the query string.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed run list or backend rejection.
    """
    checked_filters = checked_query_filter(request=request, filters=filters)
    outcome = await DagRunApplication(calling=calling).fetch_dag_runs(
        workspace_id=workspace_id, filters=checked_filters
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunListResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/{dag_run_id}",
    response_model=DagRunInspectionResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def inspect_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunInspectionResponse | OrchestrationBackendErrorResponse:
    """Read one full DAG-run inspection snapshot.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed inspection snapshot or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).inspect_dag_run(
        workspace_id=workspace_id, dag_run_id=dag_run_id
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunInspectionResponse,
        workspace_id=workspace_id,
    )
    return result


@router.delete(
    "/{dag_run_id}",
    response_model=DeleteDagRunResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def delete_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    session: FromDishka[AsyncSession],
) -> DeleteDagRunResponse | OrchestrationBackendErrorResponse:
    """Authoritatively hard-delete one DAG run and clean local Console metadata.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
        session: Request-scoped Console database session for metadata cleanup.
    Return:
        Typed hard-delete receipt or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).delete_dag_run(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        session=session,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DeleteDagRunResponse,
        workspace_id=workspace_id,
    )
    return result


@router.get(
    "/{dag_run_id}/usage",
    response_model=DagRunUsageResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def inspect_dag_run_usage_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunUsageResponse | OrchestrationBackendErrorResponse:
    """Read bounded usage receipts for one DAG run on demand.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed usage readback or backend rejection.
    """
    outcome = await DagRunUsageApplication(calling=calling).inspect_usage(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunUsageResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{dag_run_id}/members",
    response_model=DagRunMemberSchema | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def add_dag_run_member_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    payload: AddDagRunMemberRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> DagRunMemberSchema | OrchestrationBackendErrorResponse:
    """Add one typed execution identity to a DAG-run roster.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        payload: Strict DAG-run member command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed member result or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).add_dag_run_member(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DagRunMemberSchema,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{dag_run_id}/members/{member_id}/kill",
    response_model=KillDagRunMemberResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def kill_dag_run_member_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    member_id: NonNilCanonicalDagRunUUID,
    payload: KillDagRunMemberRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> KillDagRunMemberResponse | OrchestrationBackendErrorResponse:
    """Kill one member and return all source-reported cascade kills.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        dag_run_id: DAG run selected by the Gateway path.
        member_id: Member selected by the Gateway path.
        payload: Required empty request body.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed killed member list or backend rejection.
    """
    outcome = await DagRunApplication(calling=calling).kill_dag_run_member(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=KillDagRunMemberResponse,
        workspace_id=workspace_id,
    )
    return result
