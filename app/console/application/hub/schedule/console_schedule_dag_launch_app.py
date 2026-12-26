"""Scheduled DAG-run worktree resolution, ephemeral write locking, and backend launch."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import status

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    report_occurrence_transition,
)
from app.console.application.hub.schedule.console_schedule_dag_monitor_app import (
    monitor_scheduled_dag_until_terminal,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ResolvedScheduledDagContext,
    ScheduleBlockedPreflightError,
    is_write_approval_mode,
    resolve_scheduled_dag_context,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.application.hub.schedule.console_schedule_native_team_app import (
    ResolvedScheduledDagLaunchModelConfig,
    resolve_scheduled_dag_launch_model_config,
)
from app.console.application.mcp_registry.console_mcp_dag_launch_app import (
    resolve_launch_mcp_servers_from_database,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAgentSlot,
    ScheduledDagRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.dag_run.dag_run_driver_app import DagRunDriverApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
    LaunchDagRunAgentSlotSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleComposerApprovalModeEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunStateEnum,
    DagSettlementModeEnum,
    SeatCriticalityEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum

_LOGGER = logging.getLogger(__name__)
INDETERMINATE_PARKED_ERROR = (
    "INDETERMINATE: unresolved external MCP write intents require operator reconciliation"
)
_TRANSIENT_POLL_STATUS_CODES: tuple[int, ...] = (
    status.HTTP_502_BAD_GATEWAY,
    status.HTTP_503_SERVICE_UNAVAILABLE,
    status.HTTP_504_GATEWAY_TIMEOUT,
)
_MAX_TRANSIENT_POLL_RETRIES = 5

_APPROVAL_MODE_MAP: dict[ScheduleComposerApprovalModeEnum, ConsoleChatApprovalModeEnum] = {
    ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL: ConsoleChatApprovalModeEnum.READ_ONLY,
    ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME: ConsoleChatApprovalModeEnum.WORKSPACE_WRITE,
    ScheduleComposerApprovalModeEnum.FULL_ACCESS: ConsoleChatApprovalModeEnum.FULL_ACCESS,
}
_SLOT_ROLE_MAP: dict[str, DagRunLaunchSlotRoleEnum] = {
    "COORDINATOR": DagRunLaunchSlotRoleEnum.COORDINATOR,
    "RESEARCHER": DagRunLaunchSlotRoleEnum.RESEARCHER,
    "REVIEWER": DagRunLaunchSlotRoleEnum.REVIEWER,
    "SYNTHESIZER": DagRunLaunchSlotRoleEnum.SYNTHESIZER,
    "VERIFIER": DagRunLaunchSlotRoleEnum.VERIFIER,
    "WORKER": DagRunLaunchSlotRoleEnum.WORKER,
    "LEADER_CANDIDATE": DagRunLaunchSlotRoleEnum.WORKER,
}
_READ_ONLY_SCHEDULED_ROLES: tuple[DagRunLaunchSlotRoleEnum, ...] = (
    DagRunLaunchSlotRoleEnum.RESEARCHER,
    DagRunLaunchSlotRoleEnum.REVIEWER,
    DagRunLaunchSlotRoleEnum.SYNTHESIZER,
)
_ACTIVE_DAG_STATES = {
    DagRunStateEnum.ACTIVE.value,
    DagRunStateEnum.CONVERGING.value,
    DagRunStateEnum.REPLAN_REQUESTED.value,
}
_HALTED_DRIVER_STATES = {
    DagRunDriverStatusEnum.IDLE.value,
    DagRunDriverStatusEnum.PAUSED.value,
}


async def _resolve_dag_worktree_path(*, request: ScheduledDagRequest) -> str:
    """Resolve and verify the local host worktree directory before DAG-run launch.

    Args:
        request: Validated ScheduledDagRequest snapshot.
    Return:
        Verified absolute local worktree path string.
    """
    raw_host = request.workspace_host_path
    candidate_raw = (
        raw_host.strip()
        if raw_host is not None and raw_host.strip()
        else request.scope.locator.relative_root.strip()
    )
    if not candidate_raw:
        raise ScheduleBlockedPreflightError(
            "Configured DAG schedule requires a valid local workspace directory"
        )
    resolved_root, path_error = await asyncio.to_thread(
        _resolve_explicit_workspace_root, path=Path(candidate_raw)
    )
    if path_error is not None or resolved_root is None:
        raise ScheduleBlockedPreflightError(
            path_error or "Configured workspace directory is no longer available"
        )
    return str(resolved_root)


@asynccontextmanager
async def _maybe_hold_ephemeral_write_lock(
    *, lock_registry: KeyedProjectLockRegistry, workspace_id: str, write_enabled: bool
) -> AsyncGenerator[None]:
    """Acquire an exclusive per-workspace write lock for the duration of a write DAG run.

    Args:
        lock_registry: Application-scoped project lock registry.
        workspace_id: Target workspace UUID string.
        write_enabled: Whether workspace write capability is enabled.
    Return:
        AsyncGenerator context manager holding the write lock when required.
    """
    if not write_enabled:
        yield
        return
    try:
        async with lock_registry.acquire_ordered(
            keys=(f"schedule-write:{workspace_id}",), timeout_seconds=15.0
        ):
            yield
    except BaseExcept as error:
        raise ScheduleBlockedPreflightError(
            "blocked_authority: another scheduled write run currently owns this workspace."
        ) from error


def _format_launch_prompt(*, prompt: str, skill_ids: list[str]) -> str:
    """Prepend attached $skill tokens before the scheduled DAG-run prompt.

    Args:
        prompt: Base or continuity-prefixed DAG objective text.
        skill_ids: Ordered skill identifiers attached to the schedule.
    Return:
        Formatted prompt string ready for Orchestration launch.
    """
    cleaned_skills = [skill.strip() for skill in skill_ids if skill.strip()]
    base_prompt = prompt.strip()
    if not cleaned_skills:
        return base_prompt
    skill_line = " ".join(f"${skill}" for skill in cleaned_skills)
    return f"{skill_line}\n\n{base_prompt}"


def _resolve_execution_style(*, request: ScheduledDagRequest) -> DagRunExecutionStyleEnum:
    """Map scheduled DAG configuration to Orchestration's autonomous execution style.

    Args:
        request: Validated ScheduledDagRequest snapshot.
    Return:
        Resolved DagRunExecutionStyleEnum value.
    """
    if request.staged_dag_waves:
        return DagRunExecutionStyleEnum.STAGED_DAG_WAVES
    if len(request.agent_slots) <= 1 or request.autonomous_coordinator:
        return DagRunExecutionStyleEnum.AUTONOMOUS
    return DagRunExecutionStyleEnum.MANUAL_ROSTER


def _map_scheduled_agent_slots(
    *, slots: list[ScheduledAgentSlot]
) -> list[LaunchDagRunAgentSlotSchema] | None:
    """Convert configured schedule slots into launch slot overrides when present.

    Args:
        slots: Configured ScheduledAgentSlot list from ScheduledDagRequest.
    Return:
        Mapped LaunchDagRunAgentSlotSchema list, or None when empty.
    """
    if not slots:
        return None
    return [
        LaunchDagRunAgentSlotSchema(
            role=(role := _SLOT_ROLE_MAP.get(str(slot.role), DagRunLaunchSlotRoleEnum.WORKER)),
            provider=DagRunLaunchSlotProviderEnum(str(slot.provider)),
            modelId=slot.model_id,
            effect=slot.effect,
            objective=slot.objective,
            personaSkillId=None,
            allowSubagents=(
                False
                if role == DagRunLaunchSlotRoleEnum.SYNTHESIZER
                else bool(slot.allow_subagents)
            ),
            writeFiles=None if role in _READ_ONLY_SCHEDULED_ROLES else slot.write_files,
            seatCriticality=(
                SeatCriticalityEnum(slot.seat_criticality)
                if slot.seat_criticality is not None
                else None
            ),
        )
        for slot in slots
    ]


def _build_launch_request(
    *,
    title: str,
    request: ScheduledDagRequest,
    ctx: ResolvedScheduledDagContext,
    skill_ids: list[str],
    organization_id: UUID | None,
    effective_prompt: str | None = None,
    team_id: UUID | None = None,
    mcp_servers: list[LaunchDagRunMcpServerSchema] | None = None,
    model_config: ResolvedScheduledDagLaunchModelConfig | None = None,
) -> LaunchAutonomousDagRunRequest:
    """Assemble the typed autonomous DAG-run launch command for Orchestration.

    Args:
        title: Schedule title.
        request: Validated ScheduledDagRequest snapshot.
        ctx: Verified Forge/Orchestration DAG scope and permissions context.
        skill_ids: Ordered skill identifiers attached to the schedule.
        organization_id: Native Organization UUID owning team_id, or None for a legacy team.
        effective_prompt: Optional continuity-prefixed prompt override.
        team_id: Optional canonical Organization Team UUID for roster staffing.
        mcp_servers: Optional resolved workspace MCP server mounts.
        model_config: Optional dynamically resolved coordinator model and disabled exclusions.
    Return:
        Validated LaunchAutonomousDagRunRequest payload.
    """
    approval_mode = (
        _APPROVAL_MODE_MAP[ScheduleComposerApprovalModeEnum(str(request.approval_mode))]
        if request.approval_mode is not None
        else None
    )
    raw_prompt = effective_prompt if effective_prompt is not None else request.prompt
    coord_provider = (
        model_config.coordinator_provider
        if model_config is not None
        else CliEngineEnum(str(request.provider))
    )
    coord_model_id = (
        model_config.coordinator_model_id if model_config is not None else request.model_id
    )
    coord_effect = model_config.coordinator_effect if model_config is not None else request.effect
    excluded_models = (
        model_config.excluded_models
        if model_config is not None
        else (request.excluded_model_ids if request.excluded_model_ids else None)
    )
    return LaunchAutonomousDagRunRequest(
        requestId=uuid4(),
        title=title.strip() or None,
        prompt=_format_launch_prompt(prompt=raw_prompt, skill_ids=skill_ids),
        executionStyle=_resolve_execution_style(request=request),
        executionPlan=None,
        staffingPolicy=None,
        count=request.count,
        coordinatorProvider=coord_provider,
        coordinatorModelId=coord_model_id,
        coordinatorEffect=coord_effect,
        agentSlots=_map_scheduled_agent_slots(slots=request.agent_slots),
        excludedModels=excluded_models,
        approvalMode=approval_mode,
        permissions=ctx.permissions,
        defaultWorktreePath=ctx.worktree_path,
        scope=ctx.query_scope,
        scopedSource=None,
        forgeSessionId=ctx.forge_session_id,
        participantId=ctx.participant_id,
        startFromWaveIndex=None,
        priorWaveContext=None,
        reusedRosterNames=None,
        teamId=team_id,
        organizationId=organization_id,
        acceptanceCriteria=None,
        captureBaseline=None,
        taskLane=None,
        mcpServers=mcp_servers,
        settlementMode=(
            DagSettlementModeEnum(request.settlement_mode)
            if request.settlement_mode is not None
            else None
        ),
        ceoFullDelegation=request.ceo_full_delegation,
        allowDegradedCeoSettlement=request.allow_degraded_ceo_settlement,
    )


async def execute_scheduled_dag_on_backend(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    runner_calling: RunnerCalling,
    occurrence_id: str,
    claim_token: str,
    title: str,
    request: ScheduledDagRequest,
    skill_ids: list[str],
    timeout_floor_seconds: float,
    organization_id: UUID | None,
    effective_prompt: str | None = None,
    team_id: UUID | None = None,
    organizer_profile_id: str | None = None,
    max_tick_duration_seconds: int | None = None,
) -> None:
    """Launch a scheduled DAG run via Orchestration's native driver and observe until terminal.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Per-workspace exclusive write lock registry.
        forge_calling: Authenticated Forge command caller.
        orchestration_calling: Authenticated Orchestration caller.
        runner_calling: Pooled heterarchy-runner caller for mandatory MCP config sync.
        occurrence_id: Claimed schedule occurrence identifier.
        claim_token: Active occurrence claim UUID string.
        title: Schedule title.
        request: Validated ScheduledDagRequest snapshot.
        skill_ids: Ordered skill identifiers attached to the schedule.
        timeout_floor_seconds: Baseline timeout floor in seconds.
        organization_id: Native Organization UUID owning team_id, or None for a legacy team.
        effective_prompt: Optional continuity-prefixed prompt override.
        team_id: Optional canonical Organization Team UUID for roster staffing.
        organizer_profile_id: Optional bound organizer Agent Profile UUID hosting the schedule.
        max_tick_duration_seconds: Optional per-tick execution deadline in seconds.
    Return:
        None.
    """
    worktree_path = await _resolve_dag_worktree_path(request=request)
    write_enabled = is_write_approval_mode(approval_mode=request.approval_mode)
    workspace_id = request.scope.workspace_id
    recorded_run_id: str | None = None

    async with _maybe_hold_ephemeral_write_lock(
        lock_registry=lock_registry, workspace_id=str(workspace_id), write_enabled=write_enabled
    ):
        ctx = await resolve_scheduled_dag_context(
            forge_calling=forge_calling,
            orchestration_calling=orchestration_calling,
            request=request,
            resolved_worktree_path=worktree_path,
            now_ms=now_epoch_ms(),
        )
        try:
            resolved_mcp_servers = await resolve_launch_mcp_servers_from_database(
                database=database,
                workspace_id=workspace_id,
                runner_calling=runner_calling,
            )
            model_config = await resolve_scheduled_dag_launch_model_config(
                database=database,
                orchestration_calling=orchestration_calling,
                request=request,
                organization_id=organization_id,
                team_id=team_id,
                organizer_profile_id=organizer_profile_id,
            )
            launch_request = _build_launch_request(
                title=title,
                request=request,
                ctx=ctx,
                skill_ids=skill_ids,
                organization_id=organization_id,
                effective_prompt=effective_prompt,
                team_id=team_id,
                mcp_servers=resolved_mcp_servers,
                model_config=model_config,
            )
            launch_outcome = await DagRunDriverApplication(
                calling=orchestration_calling
            ).submit_prepared_dag_run(workspace_id=workspace_id, request=launch_request)
            resp = launch_outcome.response
            ok_codes = {status.HTTP_200_OK, status.HTTP_201_CREATED, status.HTTP_202_ACCEPTED}
            if (
                launch_outcome.status_code not in ok_codes
                or launch_outcome.body_kind is not UpstreamReplyKind.RESULT
                or "run" not in resp
                or "driverStatus" not in resp
            ):
                if launch_outcome.body_kind is UpstreamReplyKind.ERROR:
                    err = OrchestrationBackendErrorResponse.model_validate(resp)
                    detail = f"status={launch_outcome.status_code} {err.code}: {err.message}"
                else:
                    detail = f"status={launch_outcome.status_code} unexpected payload"
                message = f"Orchestration rejected scheduled DAG launch: {detail}"[:950]
                if (
                    status.HTTP_400_BAD_REQUEST
                    <= launch_outcome.status_code
                    < status.HTTP_500_INTERNAL_SERVER_ERROR
                ):
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.FAILED,
                        execution_id=None,
                        error=message,
                    )
                    return
                raise RuntimeError(message)

            dag_run_id = UUID(str(resp["run"]["dagRunId"]))
            recorded_run_id = str(dag_run_id)
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUN_CREATED,
                execution_id=recorded_run_id,
                error=None,
            )
            run_state = str(resp["run"]["state"])
            driver_status: str | None = str(resp["driverStatus"])
            reported_running = False
            if (
                run_state == DagRunStateEnum.ACTIVE.value
                and driver_status == DagRunDriverStatusEnum.RUNNING.value
            ):
                try:
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.RUNNING,
                        execution_id=recorded_run_id,
                        error=None,
                    )
                    reported_running = True
                except BaseExcept as conflict_error:
                    if conflict_error.status_code != status.HTTP_409_CONFLICT:
                        raise

            await monitor_scheduled_dag_until_terminal(
                database=database,
                orchestration_calling=orchestration_calling,
                workspace_id=workspace_id,
                dag_run_id=dag_run_id,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                initial_run_state=run_state,
                initial_driver_status=driver_status,
                initial_terminal_disposition=None,
                initial_terminal_summary=None,
                initially_reported_running=reported_running,
                timeout_floor_seconds=timeout_floor_seconds,
                max_tick_duration_seconds=max_tick_duration_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if recorded_run_id is None:
                raise
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=recorded_run_id,
                error=str(error)[:500] or "Scheduled DAG execution encountered an error",
            )
