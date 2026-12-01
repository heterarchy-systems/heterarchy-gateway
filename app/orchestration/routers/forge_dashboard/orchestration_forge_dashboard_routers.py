"""Read-only Gateway routes for Forge Goal and DAG dashboard state."""

from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.forge_dashboard_app import ForgeDashboardApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.forge_dashboard.orchestration_forge_dashboard_schema import (
    ForgeDagProgressRequest,
    ForgeDagProgressResponse,
    ForgeGoalListRequest,
    ForgeGoalListResponse,
)
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept

router = APIRouter(
    prefix="/workspaces",
    tags=["orchestration-forge-dashboard"],
    route_class=DishkaRoute,
)


def _validate_workspace_scope(workspace_id: UUID, request_scope_workspace_id: UUID) -> None:
    """Fail closed when a selector's scope differs from its route identity.

    Args:
        workspace_id: Workspace selected by the public route.
        request_scope_workspace_id: Workspace carried by the source scope.
    Return:
        None.
    """
    if workspace_id.int == 0 or workspace_id != request_scope_workspace_id:
        raise OrchestrationExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="orchestration_invalid_request",
            message="Forge dashboard scope does not match the Workspace path",
            retryable=False,
            workspace_id=workspace_id,
        )


@router.post(
    "/{workspace_id}/forge/goal-list",
    response_model=ForgeGoalListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def list_forge_goals_route(
    workspace_id: UUID,
    payload: ForgeGoalListRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ForgeGoalListResponse | OrchestrationBackendErrorResponse:
    """Expose read-only Goal choices for a Workspace Activity.

    Args:
        workspace_id: Workspace identity selected by the public route.
        payload: Strict Goal list selector.
        response: FastAPI response carrying the source status.
        calling: Request-scoped Orchestration caller.
    Return:
        Source Goal choices or the backend-owned rejection body.
    """
    _validate_workspace_scope(
        workspace_id=workspace_id,
        request_scope_workspace_id=payload.scope.workspace_id,
    )
    outcome = await ForgeDashboardApplication(orchestration_calling=calling).list_goals(
        workspace_id=workspace_id, request=payload
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ForgeGoalListResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{workspace_id}/forge/dag-progress",
    response_model=ForgeDagProgressResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def read_forge_dag_progress_route(
    workspace_id: UUID,
    payload: ForgeDagProgressRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ForgeDagProgressResponse | OrchestrationBackendErrorResponse:
    """Expose identity-bound, read-only DAG progress and canonical settlement.

    Args:
        workspace_id: Workspace identity selected by the public route.
        payload: Strict Activity and Goal selector.
        response: FastAPI response carrying the source status.
        calling: Request-scoped Orchestration caller.
    Return:
        Source DAG progress or the backend-owned rejection body.
    """
    _validate_workspace_scope(
        workspace_id=workspace_id,
        request_scope_workspace_id=payload.scope.workspace_id,
    )
    outcome = await ForgeDashboardApplication(orchestration_calling=calling).fetch_dag_progress(
        workspace_id=workspace_id, request=payload
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ForgeDagProgressResponse,
        workspace_id=workspace_id,
    )
    return result
