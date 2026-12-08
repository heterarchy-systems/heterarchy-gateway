"""Thin backend daemon executor delegating scheduled DAG runs to Orchestration's native driver."""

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
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ResolvedScheduledDagContext,
    ScheduleBlockedPreflightError,
    is_write_approval_mode,
    resolve_scheduled_dag_context,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.hub.console_schedule_schema import (
    ReportScheduleOccurrenceRequest,
    ScheduledAgentSlot,
    ScheduledDagRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.dag_run.dag_run_driver_app import DagRunDriverApplication
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
    LaunchDagRunAgentSlotSchema,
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
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunStateEnum,
    DagRunTerminalDispositionEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum

_APPROVAL_MODE_MAP: dict[ScheduleComposerApprovalModeEnum, ConsoleChatApprovalModeEnum] = {
    ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL: ConsoleChatApprovalModeEnum.READ_ONLY,
    ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME: ConsoleChatApprovalModeEnum.WORKSPACE_WRITE,
    ScheduleComposerApprovalModeEnum.FULL_ACCESS: ConsoleChatApprovalModeEnum.FULL_ACCESS,
}
_SLOT_ROLE_MAP: dict[str, DagRunLaunchSlotRoleEnum] = {
    "COORDINATOR": DagRunLaunchSlotRoleEnum.COORDINATOR,
    "VERIFIER": DagRunLaunchSlotRoleEnum.VERIFIER,
    "WORKER": DagRunLaunchSlotRoleEnum.WORKER,
    "LEADER_CANDIDATE": DagRunLaunchSlotRoleEnum.WORKER,
}


async def _resolve_dag_worktree_path(*, request: ScheduledDagRequest) -> str:
    """Resolve and verify the local host worktree directory before DAG-run launch."""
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
    """Acquire an exclusive per-workspace write lock for the duration of a write DAG run."""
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
    """Prepend attached $skill tokens before the scheduled DAG-run prompt."""
    cleaned_skills = [skill.strip() for skill in skill_ids if skill.strip()]
    base_prompt = prompt.strip()
    if not cleaned_skills:
        return base_prompt
    skill_line = " ".join(f"${skill}" for skill in cleaned_skills)
    return f"{skill_line}\n\n{base_prompt}"


def _resolve_execution_style(*, request: ScheduledDagRequest) -> DagRunExecutionStyleEnum:
    """Map scheduled DAG configuration to Orchestration's autonomous execution style."""
    if request.staged_dag_waves:
        return DagRunExecutionStyleEnum.STAGED_DAG_WAVES
    if len(request.agent_slots) <= 1 or request.autonomous_coordinator:
        return DagRunExecutionStyleEnum.AUTONOMOUS
    return DagRunExecutionStyleEnum.MANUAL_ROSTER


def _map_scheduled_agent_slots(
    *,
    slots: list[ScheduledAgentSlot],
) -> list[LaunchDagRunAgentSlotSchema] | None:
    """Convert configured schedule slots into launch slot overrides when present."""
    if not slots:
        return None
    mapped: list[LaunchDagRunAgentSlotSchema] = []
    for slot in slots:
        mapped.append(
            LaunchDagRunAgentSlotSchema(
                role=_SLOT_ROLE_MAP.get(str(slot.role), DagRunLaunchSlotRoleEnum.WORKER),
                provider=DagRunLaunchSlotProviderEnum(str(slot.provider)),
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
    request: ScheduledDagRequest,
    ctx: ResolvedScheduledDagContext,
    skill_ids: list[str],
) -> LaunchAutonomousDagRunRequest:
    """Assemble the typed autonomous DAG-run launch command for Orchestration."""
    approval_mode = (
        _APPROVAL_MODE_MAP[ScheduleComposerApprovalModeEnum(str(request.approval_mode))]
        if request.approval_mode is not None
        else None
    )
    cleaned_title = title.strip() or None
    excluded_models = request.excluded_model_ids if request.excluded_model_ids else None
    return LaunchAutonomousDagRunRequest(
        requestId=uuid4(),
        title=cleaned_title,
        prompt=_format_launch_prompt(prompt=request.prompt, skill_ids=skill_ids),
        executionStyle=_resolve_execution_style(request=request),
        executionPlan=None,
        staffingPolicy=None,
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
        teamId=None,
    )


def _resolve_terminal_report(
    *,
    run_state: str,
    driver_status: str | None,
    terminal_disposition: str | None,
) -> tuple[ScheduleReportStatusEnum, str | None]:
    """Map final observed Orchestration DAG-run and driver states to a schedule receipt."""
    if run_state in {
        DagRunStateEnum.SETTLED.value,
        DagRunStateEnum.CANDIDATE_READY.value,
    }:
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if (
        run_state == DagRunStateEnum.ACTIVE.value
        and driver_status == DagRunDriverStatusEnum.IDLE.value
        and terminal_disposition == DagRunTerminalDispositionEnum.DELIVERED.value
    ):
        return (ScheduleReportStatusEnum.COMPLETED, None)
    if run_state == DagRunStateEnum.ABORTED.value:
        return (ScheduleReportStatusEnum.FAILED, "Scheduled DAG run was aborted")
    detail = (
        f"Scheduled DAG halted unsettled "
        f"(state={run_state}, driverStatus={driver_status}, "
        f"terminalDisposition={terminal_disposition})"
    )
    return (ScheduleReportStatusEnum.DISPATCH_UNKNOWN, detail)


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
) -> None:
    """Launch a scheduled DAG run via Orchestration's native driver and observe until terminal."""
    worktree_path = await _resolve_dag_worktree_path(request=request)
    write_enabled = is_write_approval_mode(approval_mode=request.approval_mode)
    workspace_id = request.scope.workspace_id
    recorded_run_id: str | None = None

    async with _maybe_hold_ephemeral_write_lock(
        lock_registry=lock_registry,
        workspace_id=str(workspace_id),
        write_enabled=write_enabled,
    ):
        ctx = await resolve_scheduled_dag_context(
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
            launch_outcome = await DagRunDriverApplication(
                calling=orchestration_calling
            ).launch_dag_run(
                workspace_id=workspace_id,
                request=launch_request,
            )
            launch_response = launch_outcome.response
            if (
                launch_outcome.status_code
                not in {
                    status.HTTP_200_OK,
                    status.HTTP_201_CREATED,
                    status.HTTP_202_ACCEPTED,
                }
                or launch_outcome.body_kind is not UpstreamReplyKind.RESULT
                or "run" not in launch_response
                or "driverStatus" not in launch_response
            ):
                raise RuntimeError("Orchestration rejected scheduled DAG launch")

            dag_run_id = UUID(str(launch_response["run"]["dagRunId"]))
            recorded_run_id = str(dag_run_id)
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
                run_state == DagRunStateEnum.ACTIVE.value
                and driver_status == DagRunDriverStatusEnum.RUNNING.value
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

            run_app = DagRunApplication(calling=orchestration_calling)
            poll_interval = max(
                0.05,
                int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000.0,
            )
            max_runtime = max(
                float(timeout_floor_seconds),
                int(ScheduleBudgetEnum.DAG_RUN_TURN_EXECUTION_TIMEOUT_MS) / 1000.0,
            )
            deadline = time.monotonic() + max_runtime
            first_poll = True

            while run_state in {
                DagRunStateEnum.ACTIVE.value,
                DagRunStateEnum.CONVERGING.value,
                DagRunStateEnum.REPLAN_REQUESTED.value,
            } and driver_status not in {
                DagRunDriverStatusEnum.IDLE.value,
                DagRunDriverStatusEnum.PAUSED.value,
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
                        error="Scheduled DAG exceeded observation runtime before settling",
                    )
                    return
                sleep_for = min(
                    remaining,
                    min(0.05, poll_interval) if first_poll else poll_interval,
                )
                first_poll = False
                await asyncio.sleep(sleep_for)
                inspected = await run_app.inspect_dag_run(
                    workspace_id=workspace_id,
                    dag_run_id=dag_run_id,
                )
                inspected_response = inspected.response
                if (
                    inspected.status_code != status.HTTP_200_OK
                    or inspected.body_kind is not UpstreamReplyKind.RESULT
                    or "run" not in inspected_response
                ):
                    raise RuntimeError("Orchestration rejected scheduled DAG status inspection")
                run_state = str(inspected_response["run"]["state"])
                raw_driver = inspected_response["driverStatus"]
                driver_status = str(raw_driver) if raw_driver is not None else None
                raw_disp = inspected_response["terminalDisposition"]
                terminal_disposition = str(raw_disp) if raw_disp is not None else None
                if (
                    not reported_running
                    and run_state == DagRunStateEnum.ACTIVE.value
                    and driver_status == DagRunDriverStatusEnum.RUNNING.value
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
                error=str(error)[:500] or "Scheduled DAG execution encountered an error",
            )
