"""HTTP route entry point for the Console DAG-run launch preflight BFF."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.dag_run.console_dag_context_pack_app import (
    ConsoleDagRunContextPackApplication,
)
from app.console.application.dag_run.console_dag_convergence_app import (
    ConsoleDagRunConvergenceApplication,
)
from app.console.application.dag_run.console_dag_run_launch_app import (
    ConsoleDagRunLaunchApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.dag_run.console_dag_context_pack_schema import (
    AssembleTurnContextPackRequest,
    TurnContextPackSchema,
)
from app.console.schema.dag_run.console_dag_convergence_schema import (
    ConsoleDagRunConvergenceResponse,
    EdgeDispatchedPromptReceiptSchema,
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
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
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
    alexandria_calling: FromDishka[AlexandriaCalling],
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
        alexandria_calling: Pooled Alexandria HTTP caller for optional G3 context packs.
    Return:
        ConsoleLaunchDagRunResponse with launched run, roster, replay indicator, and verified scope.
    """
    upstream_status, result = await ConsoleDagRunLaunchApplication(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runner_calling=runner_calling,
        session=session,
        cache_store=cache_store,
        alexandria_calling=alexandria_calling,
    ).launch_dag_run(
        workspace_id=workspace_id,
        request=payload,
    )
    response.status_code = upstream_status
    return result


@router.get(
    "/workspaces/{workspace_id}/dag-runs/{dag_run_id}/convergence",
    response_model=ConsoleDagRunConvergenceResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_console_dag_run_convergence_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ConsoleDagRunConvergenceResponse:
    """Read bounded convergence loop rounds and #seq edge prompt lineage for a DAG run.

    Args:
        workspace_id: Target Workspace UUID from the URL path.
        dag_run_id: Target DAG-run UUID from the URL path.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Validated ConsoleDagRunConvergenceResponse with round and prompt provenance records.
    """
    result = await ConsoleDagRunConvergenceApplication(
        orchestration_calling=orchestration_calling
    ).read_convergence_projection(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
    )
    return result


@router.get(
    "/workspaces/{workspace_id}/dag-runs/{dag_run_id}/events/{event_seq}/prompt-receipt",
    response_model=EdgeDispatchedPromptReceiptSchema,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_console_dag_run_edge_prompt_receipt_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    event_seq: Annotated[int, Path(ge=1, description="1-based DAG-run #seq event sequence.")],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> EdgeDispatchedPromptReceiptSchema:
    """Read one immutable #seq dispatched prompt lineage receipt for a DAG edge transition.

    Args:
        workspace_id: Target Workspace UUID from the URL path.
        dag_run_id: Target DAG-run UUID from the URL path.
        event_seq: Positive monotonic event sequence number (#seq).
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Validated EdgeDispatchedPromptReceiptSchema verifying SHA-256 prompt provenance.
    """
    result = await ConsoleDagRunConvergenceApplication(
        orchestration_calling=orchestration_calling
    ).read_edge_prompt_receipt(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        event_seq=event_seq,
    )
    return result


@router.post(
    "/dag-runs/context-pack",
    response_model=TurnContextPackSchema,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def assemble_console_dag_run_context_pack_route(
    payload: AssembleTurnContextPackRequest,
    alexandria_calling: FromDishka[AlexandriaCalling],
) -> TurnContextPackSchema:
    """Assemble or preview a bounded G3 TurnContextPack combining CodeGraph and Alexandria slices.

    Args:
        payload: Strict G3 seed paths, objective goal, budgets, and previouslyDelivered hashes.
        alexandria_calling: Pooled Alexandria HTTP caller.
    Return:
        Fail-open TurnContextPackSchema bounded within strict CodeGraph/Alexandria byte caps.
    """
    result = await ConsoleDagRunContextPackApplication(
        alexandria_calling=alexandria_calling,
    ).assemble_context_pack(request=payload)
    return result
