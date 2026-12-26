"""HTTP route entry points for Console Hub metadata and schedule execution intents."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_hub_app import ConsoleHubApplication
from app.console.application.hub.console_mcp_discovery_app import ConsoleMcpDiscoveryApplication
from app.console.application.hub.console_project_app import (
    ConsoleProjectApplication,
    batch_delete_console_projects_locked,
    delete_console_project_locked,
)
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_project_scope_app import ConsoleProjectScopeApplication
from app.console.application.hub.console_project_scope_intent_store import (
    list_scope_intent_records,
    verify_operator_bearer_authorization,
)
from app.console.application.hub.console_schedule_app import (
    ConsoleScheduleApplication,
    upsert_item_metadata_locked,
)
from app.console.application.hub.console_schedule_receipt_app import (
    claim_schedule_occurrence,
    report_schedule_occurrence,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.hub.console_scheduled_run_app import load_pending_occurrences
from app.console.application.hub.schedule.console_schedule_approval_app import (
    decide_schedule_approval_entry,
    resolve_schedule_occurrence_entry,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.hub.console_hub_schema import (
    BatchDeleteConsoleProjectsRequest,
    BatchDeleteConsoleProjectsResponse,
    ConsoleItemMetaListResponse,
    ConsoleProjectsResponse,
    EnsureConsoleProjectScopeResponse,
    McpConnectionsResponse,
    SkillPackagesResponse,
    UpsertConsoleItemMetaRequest,
    UpsertConsoleProjectRequest,
    UpsertMcpConnectionRequest,
    UpsertSkillPackageRequest,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    ScopeProvisionIntentsFilter,
    ScopeProvisionIntentsResponse,
)
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceRequest,
    ClaimScheduleOccurrenceResponse,
    CreateScheduleRequest,
    DecideScheduleApprovalRequest,
    PendingScheduleRunsFilter,
    PendingScheduleRunsResponse,
    ReportScheduleOccurrenceRequest,
    ResolveScheduleOccurrenceRequest,
    RunScheduleNowRequest,
    ScheduledOccurrenceItem,
    SchedulesResponse,
    ToggleScheduleRequest,
    UpdateScheduleRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleApprovalDecisionEnum
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-hub"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/mcp-connections",
    response_model=McpConnectionsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_mcp_connections_route(
    cache_store: FromDishka[RedisCacheStore],
) -> McpConnectionsResponse:
    """List discovered and configured MCP servers across Codex and Antigravity."""
    result = await ConsoleMcpDiscoveryApplication(cache_store=cache_store).list_connections()
    return result


@router.post(
    "/mcp-connections",
    response_model=McpConnectionsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_mcp_connection_route(
    payload: UpsertMcpConnectionRequest,
    cache_store: FromDishka[RedisCacheStore],
) -> McpConnectionsResponse:
    """Upsert an MCP connection into Codex, Antigravity, or both."""
    result = await ConsoleMcpDiscoveryApplication(cache_store=cache_store).upsert_connection(
        payload=payload
    )
    return result


@router.get(
    "/skill-packages",
    response_model=SkillPackagesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_skill_packages_route(
    session: FromDishka[AsyncSession],
    database: FromDishka[ConsoleDatabase],
) -> SkillPackagesResponse:
    """Load persisted Skill Packages and discovered Codex/Antigravity skills."""
    result = await ConsoleHubApplication(session=session).list_skill_packages(
        storage_target=database.display_target()
    )
    return result


@router.post(
    "/skill-packages",
    response_model=SkillPackagesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_skill_package_route(
    payload: UpsertSkillPackageRequest,
    session: FromDishka[AsyncSession],
    database: FromDishka[ConsoleDatabase],
) -> SkillPackagesResponse:
    """Create or update a named Skill Package bundle."""
    result = await ConsoleHubApplication(session=session).upsert_skill_package(
        payload=payload,
        storage_target=database.display_target(),
    )
    return result


@router.delete(
    "/skill-packages/{package_id}",
    response_model=SkillPackagesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_skill_package_route(
    package_id: str,
    session: FromDishka[AsyncSession],
    database: FromDishka[ConsoleDatabase],
) -> SkillPackagesResponse:
    """Delete a Skill Package by identifier."""
    result = await ConsoleHubApplication(session=session).delete_skill_package(
        package_id=package_id,
        storage_target=database.display_target(),
    )
    return result


@router.get(
    "/schedules",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_schedules_route(session: FromDishka[AsyncSession]) -> SchedulesResponse:
    """List schedules, retaining an active or unresolved occurrence in last_occurrence."""
    result = await ConsoleScheduleApplication(session=session).list_schedules()
    return result


@router.post(
    "/schedules",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_schedule_route(
    request: Request,
    payload: CreateScheduleRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
) -> SchedulesResponse:
    """Create a local-only explicit schedule intent and notify the daemon runner."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleScheduleApplication(session=session).create_schedule(
        orchestration_calling=orchestration_calling,
        payload=payload,
    )
    schedule_runner.wake()
    return result


@router.put(
    "/schedules/{schedule_id}",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_schedule_route(
    schedule_id: str,
    request: Request,
    payload: UpdateScheduleRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
) -> SchedulesResponse:
    """Update a schedule entry via REST UI and notify the daemon runner."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleScheduleApplication(session=session).update_schedule(
        orchestration_calling=orchestration_calling,
        schedule_id=schedule_id,
        payload=payload,
    )
    schedule_runner.wake()
    return result


@router.patch(
    "/schedules/{schedule_id}",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def toggle_schedule_route(
    schedule_id: str,
    request: Request,
    payload: ToggleScheduleRequest,
    session: FromDishka[AsyncSession],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
) -> SchedulesResponse:
    """Pause or resume admission of future local occurrences."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleScheduleApplication(session=session).toggle_schedule(
        schedule_id=schedule_id,
        payload=payload,
    )
    if payload.enabled:
        schedule_runner.wake()
    return result


@router.post(
    "/schedules/{schedule_id}/approval",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def decide_schedule_approval_route(
    schedule_id: str,
    request: Request,
    payload: DecideScheduleApprovalRequest,
    session: FromDishka[AsyncSession],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
) -> SchedulesResponse:
    """Approve or reject a schedule awaiting CEO authorization."""
    ensure_local_cli_chat_request(request=request)
    result = await decide_schedule_approval_entry(
        session=session,
        schedule_id=schedule_id,
        payload=payload,
    )
    if payload.decision == ScheduleApprovalDecisionEnum.APPROVE:
        schedule_runner.wake()
    return result


@router.post(
    "/schedules/{schedule_id}/run-now",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def run_schedule_now_route(
    schedule_id: str,
    request: Request,
    payload: RunScheduleNowRequest,
    session: FromDishka[AsyncSession],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
) -> SchedulesResponse:
    """Replay a matching request or admit a run only without an unresolved predecessor."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleScheduleApplication(session=session).run_schedule_now(
        schedule_id=schedule_id,
        payload=payload,
    )
    schedule_runner.wake()
    return result


@router.delete(
    "/schedules/{schedule_id}",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_schedule_route(
    schedule_id: str,
    request: Request,
    session: FromDishka[AsyncSession],
) -> SchedulesResponse:
    """Remove future schedule intent while preserving admitted occurrence history."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleScheduleApplication(session=session).delete_schedule(
        schedule_id=schedule_id
    )
    return result


@router.get(
    "/schedule-runs/pending",
    response_model=PendingScheduleRunsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def pending_schedule_runs_route(
    request: Request,
    filters: Annotated[PendingScheduleRunsFilter, Query()],
    session: FromDishka[AsyncSession],
) -> PendingScheduleRunsResponse:
    """Return a bounded set of immutable local actions waiting for desktop execution."""
    ensure_local_cli_chat_request(request=request)
    checked_query_filter(request=request, filters=filters)
    result = await load_pending_occurrences(
        session=session, limit=filters.limit, now_ms=now_epoch_ms()
    )
    return result


@router.post(
    "/schedule-runs/{occurrence_id}/claim",
    response_model=ClaimScheduleOccurrenceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def claim_schedule_run_route(
    occurrence_id: str,
    request: Request,
    payload: ClaimScheduleOccurrenceRequest,
    session: FromDishka[AsyncSession],
) -> ClaimScheduleOccurrenceResponse:
    """Grant exactly one local executor the right to start a pending occurrence."""
    ensure_local_cli_chat_request(request=request)
    result = await claim_schedule_occurrence(
        session=session,
        occurrence_id=occurrence_id,
        payload=payload,
        now_ms=now_epoch_ms(),
    )
    return result


@router.post(
    "/schedule-runs/{occurrence_id}/report",
    response_model=ScheduledOccurrenceItem,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def report_schedule_run_route(
    occurrence_id: str,
    request: Request,
    payload: ReportScheduleOccurrenceRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ScheduledOccurrenceItem:
    """Record a local executor receipt after checking the source owner when terminal."""
    ensure_local_cli_chat_request(request=request)
    result = await report_schedule_occurrence(
        session=session,
        occurrence_id=occurrence_id,
        payload=payload,
        now_ms=now_epoch_ms(),
        orchestration_calling=orchestration_calling,
    )
    return result


@router.post(
    "/schedule-runs/{occurrence_id}/resolve",
    response_model=SchedulesResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def resolve_schedule_run_route(
    occurrence_id: str,
    request: Request,
    payload: ResolveScheduleOccurrenceRequest,
    session: FromDishka[AsyncSession],
) -> SchedulesResponse:
    """Resolve an interrupted dispatch_unknown or parked occurrence as failed or completed."""
    ensure_local_cli_chat_request(request=request)
    result = await resolve_schedule_occurrence_entry(
        session=session,
        occurrence_id=occurrence_id,
        payload=payload,
    )
    return result


@router.get(
    "/item-metadata",
    response_model=ConsoleItemMetaListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_item_metadata_route(
    session: FromDishka[AsyncSession],
) -> ConsoleItemMetaListResponse:
    """List persisted rename, favorite, and metadata records."""
    result = await ConsoleHubApplication(session=session).list_item_metadata()
    return result


@router.post(
    "/item-metadata",
    response_model=ConsoleItemMetaListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_item_metadata_route(
    payload: UpsertConsoleItemMetaRequest,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
) -> ConsoleItemMetaListResponse:
    """Upsert rename, favorite, parent, or mode metadata for one console item."""
    result = await upsert_item_metadata_locked(
        database=database,
        lock_registry=lock_registry,
        payload=payload,
    )
    return result


@router.get(
    "/projects",
    response_model=ConsoleProjectsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_console_projects_route(
    session: FromDishka[AsyncSession],
) -> ConsoleProjectsResponse:
    """List persisted user-registered local Console projects."""
    result = await ConsoleProjectApplication(session=session).list_projects()
    return result


@router.post(
    "/projects",
    response_model=ConsoleProjectsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_console_project_route(
    payload: UpsertConsoleProjectRequest,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ConsoleProjectsResponse:
    """Register or update a persistent local Console project folder."""
    result = await ConsoleProjectScopeApplication(
        database=database,
        lock_registry=lock_registry,
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
    ).upsert_project_and_try_ensure_scope(payload=payload)
    return result


@router.get(
    "/projects/scope-intents",
    response_model=ScopeProvisionIntentsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_console_project_scope_intents_route(
    request: Request,
    filters: Annotated[ScopeProvisionIntentsFilter, Query()],
    database: FromDishka[ConsoleDatabase],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> ScopeProvisionIntentsResponse:
    """List durable scope provisioning intent records (including deleted projects) for operators."""
    checked = checked_query_filter(request=request, filters=filters)
    authorization = request.headers.get("x-orchestration-authorization") or request.headers.get(
        "authorization"
    )
    await verify_operator_bearer_authorization(
        authorization=authorization,
        local_auth=runtime_settings.local_auth,
    )
    result = await list_scope_intent_records(database=database, filters=checked)
    return result


@router.post(
    "/projects/{project_id}/ensure-scope",
    response_model=EnsureConsoleProjectScopeResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def ensure_console_project_scope_route(
    project_id: str,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> EnsureConsoleProjectScopeResponse:
    """Ensure a persisted Console project has Forge Location/Workspace and active Orchestration Scope."""
    result = await ConsoleProjectScopeApplication(
        database=database,
        lock_registry=lock_registry,
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
    ).ensure_scope(project_id=project_id)
    return result


@router.delete(
    "/projects/{project_id}",
    response_model=ConsoleProjectsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_console_project_route(
    project_id: str,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ConsoleProjectsResponse:
    """Archive the project's idle Organizations, remove orphan Forge locations, and hard-delete."""
    result = await delete_console_project_locked(
        database=database,
        lock_registry=lock_registry,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
        forge_calling=forge_calling,
    )
    return result


@router.post(
    "/projects/batch-delete",
    response_model=BatchDeleteConsoleProjectsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def batch_delete_console_projects_route(
    payload: BatchDeleteConsoleProjectsRequest,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> BatchDeleteConsoleProjectsResponse:
    """Archive the projects' idle Organizations, remove orphan Forge locations, and hard-delete."""
    result = await batch_delete_console_projects_locked(
        database=database,
        lock_registry=lock_registry,
        orchestration_calling=orchestration_calling,
        project_ids=payload.project_ids,
        expected_project=payload.expected_project,
        forge_calling=forge_calling,
    )
    return result
