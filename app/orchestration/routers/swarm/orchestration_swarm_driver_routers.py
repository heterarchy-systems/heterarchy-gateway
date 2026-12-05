"""Typed HTTP entrypoints for autonomous Swarm driver launch, pause, and resume."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.orchestration.application.swarm.swarm_driver_app import SwarmDriverApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_control_schema import (
    PauseAutonomousSwarmRequest,
    ResumeAutonomousSwarmRequest,
    SwarmDriverControlResponse,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    LaunchAutonomousSwarmRequest,
    LaunchAutonomousSwarmResponse,
)
from app.orchestration.schema.types.swarm_types import NonNilCanonicalSwarmUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.types.http_types import ResponseModels

router = APIRouter(
    prefix="/workspaces/{workspace_id}/swarms",
    tags=["orchestration-swarm-driver"],
    route_class=DishkaRoute,
)

_LAUNCH_RUN_RESPONSES: ResponseModels = build_idempotent_replay_responses(
    model=LaunchAutonomousSwarmResponse,
)


@router.post(
    "/launch",
    response_model=LaunchAutonomousSwarmResponse | OrchestrationBackendErrorResponse,
    responses=_LAUNCH_RUN_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def launch_swarm_run_route(
    workspace_id: NonNilCanonicalSwarmUUID,
    payload: LaunchAutonomousSwarmRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> LaunchAutonomousSwarmResponse | OrchestrationBackendErrorResponse:
    """Launch or replay an autonomous backend-driven Swarm run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        payload: Strict autonomous Swarm launch command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed launch response or backend rejection.
    """
    outcome = await SwarmDriverApplication(calling=calling).launch_swarm_run(
        workspace_id=workspace_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=LaunchAutonomousSwarmResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{swarm_run_id}/pause",
    response_model=SwarmDriverControlResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def pause_swarm_run_route(
    workspace_id: NonNilCanonicalSwarmUUID,
    swarm_run_id: NonNilCanonicalSwarmUUID,
    payload: PauseAutonomousSwarmRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> SwarmDriverControlResponse | OrchestrationBackendErrorResponse:
    """Pause an active autonomous Swarm driver without aborting the run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        swarm_run_id: Swarm run selected by the Gateway path.
        payload: Strict autonomous pause command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed control response or backend rejection.
    """
    outcome = await SwarmDriverApplication(calling=calling).pause_swarm_run(
        workspace_id=workspace_id,
        swarm_run_id=swarm_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=SwarmDriverControlResponse,
        workspace_id=workspace_id,
    )
    return result


@router.post(
    "/{swarm_run_id}/resume",
    response_model=SwarmDriverControlResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def resume_swarm_run_route(
    workspace_id: NonNilCanonicalSwarmUUID,
    swarm_run_id: NonNilCanonicalSwarmUUID,
    payload: ResumeAutonomousSwarmRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> SwarmDriverControlResponse | OrchestrationBackendErrorResponse:
    """Resume a paused or idle active autonomous Swarm run.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        swarm_run_id: Swarm run selected by the Gateway path.
        payload: Strict autonomous resume command.
        response: HTTP response carrying the original source status.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed control response or backend rejection.
    """
    outcome = await SwarmDriverApplication(calling=calling).resume_swarm_run(
        workspace_id=workspace_id,
        swarm_run_id=swarm_run_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=SwarmDriverControlResponse,
        workspace_id=workspace_id,
    )
    return result
