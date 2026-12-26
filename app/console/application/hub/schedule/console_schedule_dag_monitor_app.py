"""Scheduled DAG-run inspection extraction, backoff polling, and terminal monitoring loop."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.console.application.hub.schedule.console_schedule_continuity_app import (
    report_occurrence_transition,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.dag_run.dag_run_event_app import DagRunConvergenceApplication
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunEscalationDict,
    DagRunInspectionResponseDict,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import (
    AbortDagRunRequest,
)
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
    DagRunLaunchSlotRoleEnum,
    DagRunStateEnum,
    DagRunTerminalDispositionEnum,
    SettlementQualityEnum,
)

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
    escalation_reason_code: str | None,
    escalation_summary: str | None,
    settlement_quality: SettlementQualityEnum | None,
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


_POLL_RETRY_BASE_SECONDS = 0.5


async def read_with_poll_backoff[ReadT](
    *, read: Callable[[], Awaitable[ReadT]], deadline: float | None
) -> ReadT:
    """Repeat one monitor read up to 5 times on transient 502/503/504/network errors.

    Args:
        read: Source read to perform; any other error it raises passes through.
        deadline: Optional monotonic deadline capping retry sleeps.
    Return:
        First successful read.
    """
    consecutive_transient_errors = 0
    while True:
        try:
            result = await read()
            return result
        except httpx.HTTPError, OSError, TimeoutError:
            transient_status = status.HTTP_503_SERVICE_UNAVAILABLE
        except BaseExcept as calling_error:
            if calling_error.status_code not in _TRANSIENT_POLL_STATUS_CODES:
                raise
            transient_status = calling_error.status_code
        consecutive_transient_errors += 1
        if consecutive_transient_errors > _MAX_TRANSIENT_POLL_RETRIES:
            raise RuntimeError(
                f"Orchestration inspection failed after transient retries (HTTP {transient_status})"
            )
        backoff = min(8.0, _POLL_RETRY_BASE_SECONDS * (2 ** (consecutive_transient_errors - 1)))
        if deadline is not None:
            backoff = min(deadline - time.monotonic(), backoff)
        if backoff > 0:
            await asyncio.sleep(backoff)


async def inspect_dag_run_with_backoff(
    *,
    run_app: DagRunApplication,
    workspace_id: UUID,
    dag_run_id: UUID,
    deadline: float | None,
) -> OrchestrationOutcomeDto[DagRunInspectionResponseDict]:
    """Inspect a DAG run, retrying transient failures.

    Args:
        run_app: Request-scoped DagRunApplication instance.
        workspace_id: Workspace UUID owning the DAG run.
        dag_run_id: Target DAG-run UUID.
        deadline: Optional monotonic deadline capping retry sleeps.
    Return:
        Validated OrchestrationOutcomeDto from inspect_dag_run.
    """

    async def inspect_once() -> OrchestrationOutcomeDto[DagRunInspectionResponseDict]:
        """Inspect once, raising a transient upstream status so that it is retried.

        Args:
            None.
        Return:
            Inspection outcome with a non-transient status.
        """
        outcome = await run_app.inspect_dag_run(workspace_id=workspace_id, dag_run_id=dag_run_id)
        if outcome.status_code in _TRANSIENT_POLL_STATUS_CODES:
            raise BaseExcept(
                status_code=outcome.status_code,
                code="DAG_RUN_INSPECTION_UNAVAILABLE",
                message="Orchestration could not answer the DAG run inspection",
                retryable=True,
            )
        return outcome

    try:
        inspected = await read_with_poll_backoff(read=inspect_once, deadline=deadline)
    except BaseExcept as error:
        raise RuntimeError("Orchestration rejected scheduled DAG status inspection") from error
    return inspected


async def _abort_timed_out_dag_run(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    run_app: DagRunApplication,
    workspace_id: UUID,
    dag_run_id: UUID,
) -> tuple[ScheduleReportStatusEnum, str]:
    """Abort an overdue run and report FAILED, or PARKED when its effects are indeterminate."""
    failed = (
        ScheduleReportStatusEnum.FAILED,
        "Scheduled DAG exceeded max tick duration and was aborted",
    )
    try:
        await DagRunConvergenceApplication(orchestration_calling=orchestration_calling).abort(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            request=AbortDagRunRequest(),
            database=database,
        )
    except BaseExcept, OSError, RuntimeError:
        _LOGGER.warning("Failed explicit abort on timed-out DAG run %s", dag_run_id)
    try:
        inspected = await inspect_dag_run_with_backoff(
            run_app=run_app, workspace_id=workspace_id, dag_run_id=dag_run_id, deadline=None
        )
    except RuntimeError, BaseExcept, OSError:
        return failed
    response = inspected.response
    if (
        inspected.status_code != status.HTTP_200_OK
        or inspected.body_kind is not UpstreamReplyKind.RESULT
        or "run" not in response
    ):
        return failed
    reason_code, _ = extract_inspection_escalation_details(response=response)
    if (
        reason_code == DagRunEscalationReasonCodeEnum.EFFECTOR_INDETERMINATE.value
        or extract_inspection_settlement_quality(response=response)
        == SettlementQualityEnum.INDETERMINATE
    ):
        return ScheduleReportStatusEnum.PARKED, INDETERMINATE_PARKED_ERROR
    return failed


def scheduled_run_max_runtime_seconds(
    *, timeout_floor_seconds: float, max_tick_duration_seconds: int | None
) -> float:
    """Return the schedule's own timebox, or the default runtime cap when it sets none."""
    if max_tick_duration_seconds is not None:
        return float(max_tick_duration_seconds)
    return max(
        float(timeout_floor_seconds),
        int(ScheduleBudgetEnum.DAG_RUN_TURN_EXECUTION_TIMEOUT_MS) / 1000.0,
    )


async def report_running_once(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    execution_id: str,
) -> None:
    """Report RUNNING; a 409 only means the source moved on, so monitoring may continue."""
    try:
        await report_occurrence_transition(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.RUNNING,
            execution_id=execution_id,
            error=None,
            result_summary=None,
            settlement_quality=None,
        )
    except HTTPException as conflict:
        if conflict.status_code != status.HTTP_409_CONFLICT:
            raise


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
    max_tick_duration_seconds: int | None,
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
        initially_reported_running: Whether RUNNING was already reported.
        timeout_floor_seconds: Baseline timeout floor in seconds.
        max_tick_duration_seconds: Optional per-schedule hard runtime timebox in seconds.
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
    deadline = time.monotonic() + scheduled_run_max_runtime_seconds(
        timeout_floor_seconds=timeout_floor_seconds,
        max_tick_duration_seconds=max_tick_duration_seconds,
    )
    first_poll = True

    while run_state in _ACTIVE_DAG_STATES and driver_status not in _HALTED_DRIVER_STATES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timeout_status, timeout_error = await _abort_timed_out_dag_run(
                database=database,
                orchestration_calling=orchestration_calling,
                run_app=run_app,
                workspace_id=workspace_id,
                dag_run_id=dag_run_id,
            )
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=timeout_status,
                execution_id=recorded_run_id,
                error=timeout_error,
                result_summary=None,
                settlement_quality=None,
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
            await report_running_once(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                execution_id=recorded_run_id,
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
