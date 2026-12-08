"""HTTP route entry point for the Console DAG-run launch preflight BFF."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.dag_run.console_dag_run_launch_app import (
    ConsoleDagRunLaunchApplication,
)
from app.console.schema.dag_run.console_dag_run_schema import (
    ConsoleLaunchDagRunRequest,
    ConsoleLaunchDagRunResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
    merge_response_models,
)

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-dag-run"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)

_CONSOLE_DAG_RUN_LAUNCH_RESPONSES: ResponseModels = merge_response_models(
    build_idempotent_replay_responses(model=ConsoleLaunchDagRunResponse),
    build_response_models(
        definitions=(
            ResponseModelDefinition(
                status_code=status.HTTP_202_ACCEPTED,
                model=ConsoleLaunchDagRunResponse,
            ),
            ResponseModelDefinition(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                model=OrchestrationBackendErrorResponse,
            ),
        )
    ),
)


@router.post(
    "/workspaces/{workspace_id}/dag-runs/launch",
    response_model=ConsoleLaunchDagRunResponse,
    response_model_by_alias=True,
    responses=_CONSOLE_DAG_RUN_LAUNCH_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def launch_console_dag_run_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    payload: ConsoleLaunchDagRunRequest,
    response: Response,
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    session: FromDishka[AsyncSession],
    cache_store: FromDishka[RedisCacheStore],
) -> ConsoleLaunchDagRunResponse:
    """Verify scope, lease, DAG target, and CLI readiness, then launch or replay an autonomous DAG run.

    Args:
        workspace_id: Target Workspace UUID from the URL path.
        payload: Strict Console DAG-run launch request.
        response: FastAPI response preserving Orchestration's 200/201/202 status.
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        runner_calling: Pooled heterarchy-runner caller.
        session: Request-scoped Console database session.
        cache_store: Shared Redis cache store.
    Return:
        ConsoleLaunchDagRunResponse with launched run, roster, replay indicator, and verified scope.
    """
    upstream_status, result = await ConsoleDagRunLaunchApplication(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runner_calling=runner_calling,
        session=session,
        cache_store=cache_store,
    ).launch_dag_run(
        workspace_id=workspace_id,
        request=payload,
    )
    response.status_code = upstream_status
    return result
