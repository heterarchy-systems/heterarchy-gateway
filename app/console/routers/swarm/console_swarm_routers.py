"""HTTP route entry point for the Console Swarm launch preflight BFF."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.swarm.console_swarm_launch_app import (
    ConsoleSwarmLaunchApplication,
)
from app.console.schema.swarm.console_swarm_schema import (
    ConsoleLaunchSwarmRequest,
    ConsoleLaunchSwarmResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.types.swarm_types import NonNilCanonicalSwarmUUID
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
    tags=["console-swarm"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)

_CONSOLE_SWARM_LAUNCH_RESPONSES: ResponseModels = merge_response_models(
    build_idempotent_replay_responses(model=ConsoleLaunchSwarmResponse),
    build_response_models(
        definitions=(
            ResponseModelDefinition(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                model=OrchestrationBackendErrorResponse,
            ),
        )
    ),
)


@router.post(
    "/workspaces/{workspace_id}/swarms/launch",
    response_model=ConsoleLaunchSwarmResponse,
    response_model_by_alias=True,
    responses=_CONSOLE_SWARM_LAUNCH_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def launch_console_swarm_route(
    workspace_id: NonNilCanonicalSwarmUUID,
    payload: ConsoleLaunchSwarmRequest,
    response: Response,
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runner_calling: FromDishka[RunnerCalling],
    session: FromDishka[AsyncSession],
    cache_store: FromDishka[RedisCacheStore],
) -> ConsoleLaunchSwarmResponse:
    """Verify scope, lease, DAG target, and CLI readiness, then launch or replay an autonomous Swarm.

    Args:
        workspace_id: Target Workspace UUID from the URL path.
        payload: Strict Console Swarm launch request.
        response: FastAPI response adjusted to 200 OK on idempotent replay.
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        runner_calling: Pooled heterarchy-runner caller.
        session: Request-scoped Console database session.
        cache_store: Shared Redis cache store.
    Return:
        ConsoleLaunchSwarmResponse with launched run, roster, replay indicator, and verified scope.
    """
    result = await ConsoleSwarmLaunchApplication(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runner_calling=runner_calling,
        session=session,
        cache_store=cache_store,
    ).launch_swarm(
        workspace_id=workspace_id,
        request=payload,
    )
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return result
