"""Typed HTTP entry points for the Mixed observation routes."""

from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Header, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.mixed_module.exceptions.mixed_exceptions import (
    MIXED_DAG_GOVERNANCE_RESPONSES,
    MIXED_DAG_RUN_OVERVIEW_RESPONSES,
    MIXED_FORGE_DISPATCH_RESPONSES,
    MIXED_WORKSPACE_SKILLS_RESPONSES,
    MixedDependencyFailureResponse,
)
from app.mixed_module.schema.mixed_dag_governance_schema import (
    MixedDagGovernanceRequest,
    MixedDagGovernanceResponse,
)
from app.mixed_module.schema.mixed_dag_run_dispatch_schema import ForgeDispatchDagRunTurnRequest
from app.mixed_module.schema.mixed_dag_run_overview_schema import (
    MixedDagRunOverviewResponse,
)
from app.mixed_module.schema.mixed_workspace_skills_schema import (
    MixedWorkspaceSkillsResponse,
)
from app.mixed_module.utils.mixed_route_utils import MixedRouteExecutor, execute_forge_dispatch
from app.mixed_module.utils.mixed_skills_route_utils import MixedSkillsRouteExecutor
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DispatchDagRunTurnResponse,
)
from app.orchestration.schema.types.dag_run_types import NonNilDagRunUUID
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.mixed_module_filter import (
    MixedDagRunOverviewFilter,
    MixedWorkspaceSkillsFilter,
)
from app.shared.ingredient_element.gateway.request_trace_enums import FailureScenario
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.tracing.request_trace import TraceStore

router = APIRouter(prefix="/mixed", tags=["mixed-module"], route_class=DishkaRoute)


@router.post(
    "/workspaces/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/forge-dispatch",
    response_model=DispatchDagRunTurnResponse
    | OrchestrationBackendErrorResponse
    | MixedDependencyFailureResponse,
    responses=MIXED_FORGE_DISPATCH_RESPONSES,
)
async def mixed_forge_dispatch_dag_run_route(
    workspace_id: NonNilDagRunUUID,
    dag_run_id: NonNilDagRunUUID,
    member_id: NonNilDagRunUUID,
    payload: ForgeDispatchDagRunTurnRequest,
    response: Response,
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> (
    DispatchDagRunTurnResponse | OrchestrationBackendErrorResponse | MixedDependencyFailureResponse
):
    """Dispatch one CLI turn after resolving the current Forge lease."""
    result = await execute_forge_dispatch(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runtime_settings=runtime_settings,
        response=response,
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        payload=payload,
    )
    return result


@router.get(
    "/workspaces/{workspace_id}/dag-runs/{dag_run_id}/overview",
    response_model=MixedDagRunOverviewResponse | MixedDependencyFailureResponse,
    status_code=status.HTTP_200_OK,
    responses=MIXED_DAG_RUN_OVERVIEW_RESPONSES,
)
async def mixed_dag_run_overview_route(
    workspace_id: UUID,
    dag_run_id: UUID,
    request: Request,
    filters: Annotated[MixedDagRunOverviewFilter, Query()],
    response: Response,
    forge_authorization: Annotated[
        str,
        Header(alias="X-Forge-Authorization", min_length=1),
    ],
    orchestration_authorization: Annotated[
        str,
        Header(alias="X-Orchestration-Authorization", min_length=1),
    ],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    trace_store: FromDishka[TraceStore],
    failure_scenario: Annotated[
        FailureScenario | None,
        Header(alias="X-BFF-Failure"),
    ] = None,
) -> MixedDagRunOverviewResponse | MixedDependencyFailureResponse:
    """Return the exact Forge and Orchestration observations for one DAG run."""
    result = await MixedRouteExecutor(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runtime_settings=runtime_settings,
        trace_store=trace_store,
    ).execute_dag_run_overview(
        request=request,
        response=response,
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        filters=filters,
        failure_scenario=failure_scenario,
    )
    return result


@router.post(
    "/workspaces/{workspace_id}/dags/governance-overview",
    response_model=MixedDagGovernanceResponse | MixedDependencyFailureResponse,
    status_code=status.HTTP_200_OK,
    responses=MIXED_DAG_GOVERNANCE_RESPONSES,
)
async def mixed_dag_governance_route(
    workspace_id: UUID,
    request: MixedDagGovernanceRequest,
    response: Response,
    forge_authorization: Annotated[
        str,
        Header(alias="X-Forge-Authorization", min_length=1),
    ],
    orchestration_authorization: Annotated[
        str,
        Header(alias="X-Orchestration-Authorization", min_length=1),
    ],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    trace_store: FromDishka[TraceStore],
    failure_scenario: Annotated[
        FailureScenario | None,
        Header(alias="X-BFF-Failure"),
    ] = None,
) -> MixedDagGovernanceResponse | MixedDependencyFailureResponse:
    """Return current Forge DAG and selected Orchestration governance reads."""
    result = await MixedRouteExecutor(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        runtime_settings=runtime_settings,
        trace_store=trace_store,
    ).execute_dag_governance(
        response=response,
        workspace_id=workspace_id,
        request=request,
        failure_scenario=failure_scenario,
    )
    return result


@router.get(
    "/workspace-skills",
    response_model=MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse,
    status_code=status.HTTP_200_OK,
    responses=MIXED_WORKSPACE_SKILLS_RESPONSES,
)
async def mixed_workspace_skills_route(
    request: Request,
    filters: Annotated[MixedWorkspaceSkillsFilter, Query()],
    response: Response,
    forge_calling: FromDishka[ForgeCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    trace_store: FromDishka[TraceStore],
    session: FromDishka[AsyncSession],
    cache_store: FromDishka[RedisCacheStore],
    forge_authorization: Annotated[
        str | None,
        Header(alias="X-Forge-Authorization"),
    ] = None,
    failure_scenario: Annotated[
        FailureScenario | None,
        Header(alias="X-BFF-Failure"),
    ] = None,
) -> MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse:
    """Return read-only SKILL.md frontmatter metadata for workspace and global skills.

    Args:
        request: Incoming HTTP request retaining raw query parameters.
        filters: Optional ``workspaceId`` query selector.
        response: HTTP response carrying trace and preserved failure status.
        forge_calling: Request-scoped Forge caller when resolving a workspace root.
        runtime_settings: Configured safe global/plugin skill roots and deadlines.
        trace_store: Bounded request trace storage.
        session: Open async console database session for local Console project lookup.
        cache_store: Shared RedisCacheStore for mtime-keyed skill catalog caching.
        forge_authorization: Optional ``X-Forge-Authorization`` (required for non-Console Forge workspaces).
        failure_scenario: Optional development failure injection scenario.
    Return:
        Validated skills catalog or preserved dependency failure response.
    """
    result = await MixedSkillsRouteExecutor(
        forge_calling=forge_calling,
        runtime_settings=runtime_settings,
        trace_store=trace_store,
        session=session,
        cache_store=cache_store,
    ).execute_workspace_skills(
        request=request,
        response=response,
        filters=filters,
        forge_authorization=forge_authorization,
        failure_scenario=failure_scenario,
    )
    return result
