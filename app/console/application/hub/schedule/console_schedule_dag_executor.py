"""Thin backend daemon executor delegating scheduled DAG runs to Orchestration's native driver."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import status

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    report_occurrence_transition,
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
from app.orchestration.application.dag_run.dag_run_event_app import DagRunConvergenceApplication
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunEscalationDict,
    DagRunInspectionResponseDict,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
    LaunchDagRunAgentSlotSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import (
    AbortDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleComposerApprovalModeEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunStateEnum,
    DagRunTerminalDispositionEnum,
    DagSettlementModeEnum,
    SeatCriticalityEnum,
    SettlementQualityEnum,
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


def build_dag_result_summary(
    *,
    dag_run_id: str,
    run_state: str,
    terminal_disposition: str | None,
    terminal_summary: str | None,
) -> str:
    """Build a bounded result_summary for a completed scheduled DAG run.

    Args:
        dag_run_id: Completed Orchestration DAG-run UUID string.
        run_state: Terminal or delivered DAG-run state string.
        terminal_disposition: Optional autonomous driver terminal disposition.
        terminal_summary: Optional coordinator terminal synthesis summary from Orchestration.
    Return:
        Concise summary string bounded to RESULT_SUMMARY_MAX_CHARS.
    """
    max_chars = int(ScheduleBudgetEnum.RESULT_SUMMARY_MAX_CHARS)
    if terminal_summary is not None and terminal_summary.strip():
        return terminal_summary.strip()[:max_chars]
    disposition = terminal_disposition or "settled"
    return f"DAG run {dag_run_id} completed (state={run_state}, disposition={disposition})"[
        :max_chars
    ]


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


def extract_inspection_escalation_details(
    *,
    response: DagRunInspectionResponseDict,
) -> tuple[str | None, str | None]:
    """Extract optional escalation reason code and summary from an inspection snapshot.

    Args:
        response: Typed DagRunInspectionResponseDict returned by Orchestration.
    Return:
        Tuple of ``(reason_code, summary)`` or ``(None, None)``.
    """
    escalation: DagRunEscalationDict | None = response["activeEscalation"]
    if escalation is None:
        return (None, None)
    return (str(escalation["reasonCode"]), escalation["summary"])


def extract_inspection_settlement_quality(
    *,
    response: DagRunInspectionResponseDict,
) -> SettlementQualityEnum | None:
    """Extract optional settlement quality classification from an inspection snapshot.

    Args:
        response: Typed DagRunInspectionResponseDict returned by Orchestration.
    Return:
        SettlementQualityEnum when present, else None.
    """
    raw_quality = response["settlementQuality"]
    if raw_quality is None:
        return None
    return SettlementQualityEnum(str(raw_quality))


def _resolve_terminal_report(
    *,
    run_state: str,
    driver_status: str | None,
    terminal_disposition: str | None,
    escalation_reason_code: str | None = None,
    escalation_summary: str | None = None,
    settlement_quality: SettlementQualityEnum | None = None,
) -> tuple[ScheduleReportStatusEnum, str | None]:
    """Map final observed Orchestration DAG-run and driver states to a schedule receipt.

    Args:
        run_state: Observed Orchestration DAG-run state string.
        driver_status: Observed autonomous driver status string.
        terminal_disposition: Observed terminal disposition string.
        escalation_reason_code: Optional active escalation reason code.
        escalation_summary: Optional active escalation diagnostic summary.
        settlement_quality: Optional settlement quality classification.
    Return:
        Tuple of resolved ScheduleReportStatusEnum and optional error detail.
    """
    if (
        settlement_quality == SettlementQualityEnum.INDETERMINATE
        or escalation_reason_code == DagRunEscalationReasonCodeEnum.EFFECTOR_INDETERMINATE.value
    ):
        return (ScheduleReportStatusEnum.PARKED, INDETERMINATE_PARKED_ERROR)
    if run_state in {DagRunStateEnum.SETTLED.value, DagRunStateEnum.CANDIDATE_READY.value}:
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if (
        run_state == DagRunStateEnum.ACTIVE.value
        and driver_status == DagRunDriverStatusEnum.IDLE.value
        and terminal_disposition == DagRunTerminalDispositionEnum.DELIVERED.value
    ):
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if run_state == DagRunStateEnum.ABORTED.value:
        return (ScheduleReportStatusEnum.FAILED, "Scheduled DAG run was aborted")
    parked_idle = (
        run_state == DagRunStateEnum.ACTIVE.value
        and driver_status == DagRunDriverStatusEnum.IDLE.value
        and terminal_disposition
        in {
            DagRunTerminalDispositionEnum.HOLD_UNRESOLVED.value,
            DagRunTerminalDispositionEnum.NEEDS_USER_DECISION.value,
        }
    )
    if run_state == DagRunStateEnum.HUMAN_REVIEW.value or parked_idle:
        prefix = f"[{escalation_reason_code}] " if escalation_reason_code else ""
        reason_part = f" {escalation_summary.strip()}" if escalation_summary else ""
        detail = (
            f"Scheduled DAG parked for review ({prefix}state={run_state}, "
            f"driverStatus={driver_status}, terminalDisposition={terminal_disposition})"
            f"{reason_part}"
        )[:950]
        return (ScheduleReportStatusEnum.PARKED, detail)
    detail = (
        f"Scheduled DAG halted unsettled (state={run_state}, driverStatus={driver_status}, "
        f"terminalDisposition={terminal_disposition})"
    )
    return (ScheduleReportStatusEnum.DISPATCH_UNKNOWN, detail)


async def inspect_dag_run_with_backoff(
    *,
    run_app: DagRunApplication,
    workspace_id: UUID,
    dag_run_id: UUID,
    retry_base_seconds: float = 0.5,
    deadline: float | None = None,
) -> OrchestrationOutcomeDto[DagRunInspectionResponseDict]:
    """Inspect a DAG run with up to 5 exponential retries on transient 502/503/504/network errors.

    Args:
        run_app: Request-scoped DagRunApplication instance.
        workspace_id: Workspace UUID owning the DAG run.
        dag_run_id: Target DAG-run UUID.
        retry_base_seconds: Base delay in seconds for exponential backoff.
        deadline: Optional monotonic deadline capping retry sleeps.
    Return:
        Validated OrchestrationOutcomeDto from inspect_dag_run.
    """
    consecutive_transient_errors = 0
    while True:
        transient_status: int | None = None
        inspected: OrchestrationOutcomeDto[DagRunInspectionResponseDict] | None = None
        try:
            inspected = await run_app.inspect_dag_run(
                workspace_id=workspace_id, dag_run_id=dag_run_id
            )
        except httpx.HTTPError, OSError, TimeoutError:
            transient_status = status.HTTP_503_SERVICE_UNAVAILABLE
        except BaseExcept as calling_error:
            if calling_error.status_code not in _TRANSIENT_POLL_STATUS_CODES:
                raise RuntimeError(
                    "Orchestration rejected scheduled DAG status inspection"
                ) from calling_error
            transient_status = calling_error.status_code
        else:
            if inspected.status_code in _TRANSIENT_POLL_STATUS_CODES:
                transient_status = inspected.status_code
            else:
                return inspected
        consecutive_transient_errors += 1
        if consecutive_transient_errors > _MAX_TRANSIENT_POLL_RETRIES:
            raise RuntimeError(
                f"Orchestration inspection failed after transient retries (HTTP {transient_status})"
            )
        backoff = min(8.0, retry_base_seconds * (2 ** (consecutive_transient_errors - 1)))
        if deadline is not None:
            backoff = min(deadline - time.monotonic(), backoff)
        if backoff > 0:
            await asyncio.sleep(backoff)


async def monitor_scheduled_dag_until_terminal(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    dag_run_id: UUID,
    occurrence_id: str,
    claim_token: str,
    initial_run_state: str,
    initial_driver_status: str | None,
    initial_terminal_disposition: str | None,
    initial_terminal_summary: str | None,
    initially_reported_running: bool,
    timeout_floor_seconds: float,
    max_tick_duration_seconds: int | None = None,
    poll_retry_base_seconds: float = 0.5,
) -> None:
    """Poll an active Orchestration DAG run until it settles, parks, aborts, or times out.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        workspace_id: Workspace UUID owning the DAG run.
        dag_run_id: Launched or re-attached DAG run UUID.
        occurrence_id: Claimed schedule occurrence identifier.
        claim_token: Active occurrence claim UUID string.
        initial_run_state: Initially observed DAG-run state.
        initial_driver_status: Initially observed driver status.
        initial_terminal_disposition: Initially observed terminal disposition.
        initial_terminal_summary: Initially observed terminal summary.
        initially_reported_running: Whether RUNNING status was already persisted.
        timeout_floor_seconds: Baseline timeout floor in seconds.
        max_tick_duration_seconds: Optional per-schedule hard runtime timebox in seconds.
        poll_retry_base_seconds: Base delay in seconds for transient poll retry backoff.
    Return:
        None.
    """
    recorded_run_id = str(dag_run_id)
    run_state, driver_status = initial_run_state, initial_driver_status
    terminal_disposition, terminal_summary = initial_terminal_disposition, initial_terminal_summary
    escalation_reason_code: str | None = None
    escalation_summary: str | None = None
    settlement_quality: SettlementQualityEnum | None = None
    reported_running = initially_reported_running
    run_app = DagRunApplication(calling=orchestration_calling)
    poll_interval = max(0.05, int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000.0)
    if max_tick_duration_seconds is not None:
        max_runtime = float(max_tick_duration_seconds)
    else:
        max_runtime = max(
            float(timeout_floor_seconds),
            int(ScheduleBudgetEnum.DAG_RUN_TURN_EXECUTION_TIMEOUT_MS) / 1000.0,
        )
    deadline = time.monotonic() + max_runtime
    first_poll = True

    while run_state in _ACTIVE_DAG_STATES and driver_status not in _HALTED_DRIVER_STATES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            try:
                await DagRunConvergenceApplication(
                    orchestration_calling=orchestration_calling
                ).abort(
                    workspace_id=workspace_id,
                    dag_run_id=dag_run_id,
                    request=AbortDagRunRequest(),
                )
            except BaseExcept, OSError, RuntimeError:
                _LOGGER.warning(
                    "Failed explicit abort on timed-out DAG run %s",
                    recorded_run_id,
                )
            timeout_status = ScheduleReportStatusEnum.FAILED
            timeout_error = "Scheduled DAG exceeded max tick duration and was aborted"
            try:
                post_abort = await inspect_dag_run_with_backoff(
                    run_app=run_app,
                    workspace_id=workspace_id,
                    dag_run_id=dag_run_id,
                    retry_base_seconds=poll_retry_base_seconds,
                )
                post_resp = post_abort.response
                if (
                    post_abort.status_code == status.HTTP_200_OK
                    and post_abort.body_kind is UpstreamReplyKind.RESULT
                    and "run" in post_resp
                ):
                    post_esc_code, _post_esc_summary = extract_inspection_escalation_details(
                        response=post_resp
                    )
                    post_quality = extract_inspection_settlement_quality(response=post_resp)
                    if (
                        post_quality == SettlementQualityEnum.INDETERMINATE
                        or post_esc_code
                        == DagRunEscalationReasonCodeEnum.EFFECTOR_INDETERMINATE.value
                    ):
                        timeout_status = ScheduleReportStatusEnum.PARKED
                        timeout_error = INDETERMINATE_PARKED_ERROR
            except RuntimeError, BaseExcept, OSError:
                pass
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=timeout_status,
                execution_id=recorded_run_id,
                error=timeout_error,
            )
            return
        await asyncio.sleep(
            min(remaining, min(0.05, poll_interval) if first_poll else poll_interval)
        )
        first_poll = False
        inspected = await inspect_dag_run_with_backoff(
            run_app=run_app,
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            retry_base_seconds=poll_retry_base_seconds,
            deadline=deadline,
        )
        resp = inspected.response
        if (
            inspected.status_code != status.HTTP_200_OK
            or inspected.body_kind is not UpstreamReplyKind.RESULT
            or "run" not in resp
        ):
            raise RuntimeError("Orchestration rejected scheduled DAG status inspection")
        run_state = str(resp["run"]["state"])
        raw_driver = resp["driverStatus"]
        driver_status = str(raw_driver) if raw_driver is not None else None
        raw_disp = resp["terminalDisposition"]
        terminal_disposition = str(raw_disp) if raw_disp is not None else None
        terminal_summary = resp["terminalSummary"]
        escalation_reason_code, escalation_summary = extract_inspection_escalation_details(
            response=resp
        )
        settlement_quality = extract_inspection_settlement_quality(response=resp)
        if (
            not reported_running
            and run_state == DagRunStateEnum.ACTIVE.value
            and driver_status == DagRunDriverStatusEnum.RUNNING.value
        ):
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

    final_status, final_error = _resolve_terminal_report(
        run_state=run_state,
        driver_status=driver_status,
        terminal_disposition=terminal_disposition,
        escalation_reason_code=escalation_reason_code,
        escalation_summary=escalation_summary,
        settlement_quality=settlement_quality,
    )
    summary = (
        build_dag_result_summary(
            dag_run_id=recorded_run_id,
            run_state=run_state,
            terminal_disposition=terminal_disposition,
            terminal_summary=terminal_summary,
        )
        if final_status == ScheduleReportStatusEnum.COMPLETED
        else None
    )
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=final_status,
        execution_id=recorded_run_id,
        error=final_error,
        result_summary=summary,
        settlement_quality=(
            settlement_quality if final_status == ScheduleReportStatusEnum.COMPLETED else None
        ),
    )


async def execute_scheduled_dag_on_backend(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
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
                runner_calling=None,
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
                mcp_servers=resolved_mcp_servers or None,
                model_config=model_config,
            )
            launch_outcome = await DagRunDriverApplication(
                calling=orchestration_calling
            ).launch_dag_run(workspace_id=workspace_id, request=launch_request)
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
