"""Thin backend daemon executor delegating scheduled Swarms to Orchestration's native driver."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import status

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_receipt_app import report_schedule_occurrence
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.application.hub.schedule.console_schedule_swarm_scope_app import (
    ResolvedScheduledSwarmContext,
    ScheduleBlockedPreflightError,
    is_write_approval_mode,
    resolve_scheduled_swarm_context,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.hub.console_schedule_schema import (
    ReportScheduleOccurrenceRequest,
    ScheduledAgentSlot,
    ScheduledSwarmRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.swarm.swarm_driver_app import SwarmDriverApplication
from app.orchestration.application.swarm.swarm_run_app import SwarmRunApplication
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    LaunchAutonomousSwarmRequest,
    LaunchSwarmAgentSlotSchema,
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
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmExecutionStyleEnum,
    SwarmLaunchSlotProviderEnum,
    SwarmLaunchSlotRoleEnum,
    SwarmRunModeEnum,
    SwarmRunStateEnum,
    SwarmTerminalDispositionEnum,
)

_APPROVAL_MODE_MAP: dict[ScheduleComposerApprovalModeEnum, ConsoleChatApprovalModeEnum] = {
    ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL: ConsoleChatApprovalModeEnum.READ_ONLY,
    ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME: ConsoleChatApprovalModeEnum.WORKSPACE_WRITE,
    ScheduleComposerApprovalModeEnum.FULL_ACCESS: ConsoleChatApprovalModeEnum.FULL_ACCESS,
}
_SLOT_ROLE_MAP: dict[str, SwarmLaunchSlotRoleEnum] = {
    "COORDINATOR": SwarmLaunchSlotRoleEnum.COORDINATOR,
    "VERIFIER": SwarmLaunchSlotRoleEnum.VERIFIER,
    "WORKER": SwarmLaunchSlotRoleEnum.WORKER,
    "LEADER_CANDIDATE": SwarmLaunchSlotRoleEnum.WORKER,
}
_UNRESOLVED_DISPOSITIONS = {
    SwarmTerminalDispositionEnum.HOLD_UNRESOLVED.value,
    SwarmTerminalDispositionEnum.NEEDS_USER_DECISION.value,
}


async def _resolve_swarm_worktree_path(*, request: ScheduledSwarmRequest) -> str:
    """Resolve and verify the local host worktree directory before Swarm launch."""
    raw_host = request.workspace_host_path
    candidate_raw = (
        raw_host.strip()
        if raw_host is not None and raw_host.strip()
        else request.scope.locator.relative_root.strip()
    )
    if not candidate_raw:
        raise ScheduleBlockedPreflightError(
            "Configured Swarm schedule requires a valid local workspace directory"
        )
    resolved_root, path_error = await asyncio.to_thread(
        _resolve_explicit_workspace_root,
        path=Path(candidate_raw),
    )
    if path_error is not None or resolved_root is None:
        raise ScheduleBlockedPreflightError(
            path_error or "Configured workspace directory is no longer available"
        )
    return str(resolved_root)


@asynccontextmanager
async def _maybe_hold_ephemeral_write_lock(
    *,
    lock_registry: KeyedProjectLockRegistry,
    workspace_id: str,
    write_enabled: bool,
) -> AsyncGenerator[None]:
    """Acquire an exclusive per-workspace write lock for the duration of a write Swarm run."""
    if not write_enabled:
        yield
        return
    try:
        async with lock_registry.acquire_ordered(
            keys=(f"schedule-write:{workspace_id}",),
            timeout_seconds=15.0,
        ):
            yield
    except BaseExcept as error:
        raise ScheduleBlockedPreflightError(
            "blocked_authority: another scheduled write run currently owns this workspace."
        ) from error


async def _report_occurrence_state(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    report_status: ScheduleReportStatusEnum,
    execution_id: str | None,
    error: str | None,
) -> None:
    """Persist one verified occurrence state transition inside a short DB session."""
    async with database.create_session() as session:
        await report_schedule_occurrence(
            session=session,
            occurrence_id=occurrence_id,
            payload=ReportScheduleOccurrenceRequest(
                claim_token=UUID(claim_token),
                status=report_status,
                execution_id=execution_id,
                error=error,
            ),
            now_ms=now_epoch_ms(),
            orchestration_calling=orchestration_calling,
        )


def _format_launch_prompt(*, prompt: str, skill_ids: list[str]) -> str:
    """Prepend attached $skill tokens before the scheduled Swarm prompt."""
    cleaned_skills = [skill.strip() for skill in skill_ids if skill.strip()]
    base_prompt = prompt.strip()
    if not cleaned_skills:
        return base_prompt
    skill_line = " ".join(f"${skill}" for skill in cleaned_skills)
    return f"{skill_line}\n\n{base_prompt}"


def _resolve_execution_style(*, request: ScheduledSwarmRequest) -> SwarmExecutionStyleEnum:
    """Map scheduled Swarm configuration to Orchestration's autonomous execution style."""
    if request.staged_dag_waves:
        return SwarmExecutionStyleEnum.STAGED_DAG_WAVES
    if len(request.agent_slots) <= 1 or request.autonomous_coordinator:
        return SwarmExecutionStyleEnum.AUTONOMOUS
    return SwarmExecutionStyleEnum.MANUAL_ROSTER


def _map_scheduled_agent_slots(
    *,
    slots: list[ScheduledAgentSlot],
) -> list[LaunchSwarmAgentSlotSchema] | None:
    """Convert configured schedule slots into launch slot overrides when present."""
    if not slots:
        return None
    mapped: list[LaunchSwarmAgentSlotSchema] = []
    for slot in slots:
        mapped.append(
            LaunchSwarmAgentSlotSchema(
                role=_SLOT_ROLE_MAP.get(str(slot.role), SwarmLaunchSlotRoleEnum.WORKER),
                provider=SwarmLaunchSlotProviderEnum(str(slot.provider)),
                modelId=slot.model_id,
                effect=slot.effect,
                objective=slot.objective,
                allowSubagents=bool(slot.allow_subagents),
                writeFiles=slot.write_files,
            )
        )
    return mapped


def _build_launch_request(
    *,
    title: str,
    request: ScheduledSwarmRequest,
    ctx: ResolvedScheduledSwarmContext,
    skill_ids: list[str],
) -> LaunchAutonomousSwarmRequest:
    """Assemble the typed autonomous Swarm launch command for Orchestration."""
    approval_mode = (
        _APPROVAL_MODE_MAP[ScheduleComposerApprovalModeEnum(str(request.approval_mode))]
        if request.approval_mode is not None
        else None
    )
    cleaned_title = title.strip() or None
    excluded_models = request.excluded_model_ids if request.excluded_model_ids else None
    return LaunchAutonomousSwarmRequest(
        requestId=uuid4(),
        title=cleaned_title,
        prompt=_format_launch_prompt(prompt=request.prompt, skill_ids=skill_ids),
        mode=request.mode,
        executionStyle=_resolve_execution_style(request=request),
        count=request.count,
        coordinatorProvider=CliEngineEnum(str(request.provider)),
        coordinatorModelId=request.model_id,
        coordinatorEffect=request.effect,
        agentSlots=_map_scheduled_agent_slots(slots=request.agent_slots),
        excludedModels=excluded_models,
        approvalMode=approval_mode,
        permissions=ctx.permissions,
        defaultWorktreePath=ctx.worktree_path,
        scope=ctx.query_scope,
        forgeSessionId=ctx.forge_session_id,
        participantId=ctx.participant_id,
        startFromWaveIndex=None,
        priorWaveContext=None,
        reusedRosterNames=None,
    )


def _resolve_terminal_report(
    *,
    mode_kind: str,
    run_state: str,
    driver_status: str | None,
    terminal_disposition: str | None,
) -> tuple[ScheduleReportStatusEnum, str | None]:
    """Map final observed Orchestration Swarm run and driver states to a schedule receipt."""
    if run_state in {
        SwarmRunStateEnum.SETTLED.value,
        SwarmRunStateEnum.CANDIDATE_READY.value,
    }:
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if (
        mode_kind != SwarmRunModeEnum.STANDALONE.value
        and run_state == SwarmRunStateEnum.ACTIVE.value
        and driver_status == SwarmDriverStatusEnum.IDLE.value
        and terminal_disposition not in _UNRESOLVED_DISPOSITIONS
    ):
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if run_state == SwarmRunStateEnum.ABORTED.value:
        return (ScheduleReportStatusEnum.FAILED, "Scheduled Swarm run was aborted")
    detail = (
        f"Scheduled Swarm halted unsettled "
        f"(state={run_state}, driverStatus={driver_status}, "
        f"terminalDisposition={terminal_disposition})"
    )
    return (ScheduleReportStatusEnum.DISPATCH_UNKNOWN, detail)


async def execute_scheduled_swarm_on_backend(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    title: str,
    request: ScheduledSwarmRequest,
    skill_ids: list[str],
    timeout_floor_seconds: float,
) -> None:
    """Launch a scheduled Swarm via Orchestration's native driver and observe until terminal."""
    worktree_path = await _resolve_swarm_worktree_path(request=request)
    write_enabled = is_write_approval_mode(approval_mode=request.approval_mode)
    workspace_id = request.scope.workspace_id
    recorded_run_id: str | None = None

    async with _maybe_hold_ephemeral_write_lock(
        lock_registry=lock_registry,
        workspace_id=str(workspace_id),
        write_enabled=write_enabled,
    ):
        ctx = await resolve_scheduled_swarm_context(
            forge_calling=forge_calling,
            orchestration_calling=orchestration_calling,
            request=request,
            resolved_worktree_path=worktree_path,
            now_ms=now_epoch_ms(),
        )
        try:
            launch_request = _build_launch_request(
                title=title,
                request=request,
                ctx=ctx,
                skill_ids=skill_ids,
            )
            launch_outcome = await SwarmDriverApplication(
                calling=orchestration_calling
            ).launch_swarm_run(
                workspace_id=workspace_id,
                request=launch_request,
            )
            launch_response = launch_outcome.response
            if (
                launch_outcome.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
                or launch_outcome.body_kind is not UpstreamReplyKind.RESULT
                or "run" not in launch_response
                or "driverStatus" not in launch_response
            ):
                raise RuntimeError("Orchestration rejected scheduled Swarm launch")

            swarm_run_id = UUID(str(launch_response["run"]["swarmRunId"]))
            recorded_run_id = str(swarm_run_id)
            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUN_CREATED,
                execution_id=recorded_run_id,
                error=None,
            )

            run_state = str(launch_response["run"]["state"])
            driver_status: str | None = str(launch_response["driverStatus"])
            terminal_disposition: str | None = None
            reported_running = False
            if (
                run_state == SwarmRunStateEnum.ACTIVE.value
                and driver_status == SwarmDriverStatusEnum.RUNNING.value
            ):
                try:
                    await _report_occurrence_state(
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

            run_app = SwarmRunApplication(calling=orchestration_calling)
            poll_interval = max(
                0.05,
                int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000.0,
            )
            max_runtime = max(
                float(timeout_floor_seconds),
                int(ScheduleBudgetEnum.SWARM_TURN_EXECUTION_TIMEOUT_MS) / 1000.0,
            )
            deadline = time.monotonic() + max_runtime
            first_poll = True

            while run_state == SwarmRunStateEnum.ACTIVE.value and driver_status not in {
                SwarmDriverStatusEnum.IDLE.value,
                SwarmDriverStatusEnum.PAUSED.value,
            }:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    await _report_occurrence_state(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                        execution_id=recorded_run_id,
                        error="Scheduled Swarm exceeded observation runtime before settling",
                    )
                    return
                sleep_for = min(
                    remaining,
                    min(0.05, poll_interval) if first_poll else poll_interval,
                )
                first_poll = False
                await asyncio.sleep(sleep_for)
                inspected = await run_app.inspect_swarm_run(
                    workspace_id=workspace_id,
                    swarm_run_id=swarm_run_id,
                )
                inspected_response = inspected.response
                if (
                    inspected.status_code != status.HTTP_200_OK
                    or inspected.body_kind is not UpstreamReplyKind.RESULT
                    or "run" not in inspected_response
                ):
                    raise RuntimeError("Orchestration rejected scheduled Swarm status inspection")
                run_state = str(inspected_response["run"]["state"])
                raw_driver = inspected_response["driverStatus"]
                driver_status = str(raw_driver) if raw_driver is not None else None
                raw_disp = inspected_response["terminalDisposition"]
                terminal_disposition = str(raw_disp) if raw_disp is not None else None
                if (
                    not reported_running
                    and run_state == SwarmRunStateEnum.ACTIVE.value
                    and driver_status == SwarmDriverStatusEnum.RUNNING.value
                ):
                    await _report_occurrence_state(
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
                mode_kind=str(request.mode.kind),
                run_state=run_state,
                driver_status=driver_status,
                terminal_disposition=terminal_disposition,
            )
            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=final_status,
                execution_id=recorded_run_id,
                error=final_error,
            )
        except Exception as error:
            if recorded_run_id is None:
                raise
            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=recorded_run_id,
                error=str(error)[:500] or "Scheduled Swarm execution encountered an error",
            )
