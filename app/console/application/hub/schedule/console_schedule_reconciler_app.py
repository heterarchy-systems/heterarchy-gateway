"""Startup reconciliation and background monitor re-attachment for interrupted occurrences."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    extract_discussion_result_summary,
    report_occurrence_transition,
)
from app.console.application.hub.schedule.console_schedule_dag_executor import (
    _resolve_terminal_report,
    build_dag_result_summary,
    extract_inspection_escalation_details,
    extract_inspection_settlement_quality,
    inspect_dag_run_with_backoff,
    monitor_scheduled_dag_until_terminal,
)
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.database.console_chat_orm import ChatTurnReceiptORM
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.hub.console_schedule_schema import (
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDiscussionAction,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunStateEnum,
)

_LOGGER = logging.getLogger(__name__)
INTERRUPTED_OCCURRENCE_STATUSES: tuple[str, ...] = (
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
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


async def mark_interrupted_unknown(
    *,
    database: ConsoleDatabase,
    occurrence_id: str,
    detail: str,
) -> None:
    """Move an interrupted in-flight occurrence with no terminal source proof to dispatch_unknown.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        occurrence_id: Target interrupted occurrence identifier.
        detail: Explanation stored on the occurrence error column.
    Return:
        None.
    """
    now_ms = now_epoch_ms()
    async with database.create_session() as session:
        row = await session.get(ScheduledOccurrenceORM, occurrence_id)
        if row is None or row.status not in INTERRUPTED_OCCURRENCE_STATUSES:
            return
        changed = await session.scalar(
            update(ScheduledOccurrenceORM)
            .where(
                ScheduledOccurrenceORM.occurrence_id == occurrence_id,
                ScheduledOccurrenceORM.revision == row.revision,
            )
            .values(
                status=ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                error=detail[:500],
                updated_at_ms=now_ms,
                revision=ScheduledOccurrenceORM.revision + 1,
            )
            .returning(ScheduledOccurrenceORM.occurrence_id)
            .execution_options(synchronize_session=False)
        )
        if changed is not None:
            schedule = await session.get(ScheduleORM, row.schedule_id)
            if schedule is not None:
                schedule.last_run_at_ms = now_ms
                schedule.last_run_status = ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value
                schedule.updated_at_ms = now_ms
        await session.commit()


async def monitor_discussion_until_terminal(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    session_id: str,
    expected_workspace_id: str | None,
    initially_reported_running: bool,
) -> None:
    """Poll Orchestration Discussion session until it reaches a terminal outcome.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        occurrence_id: Claimed occurrence identifier.
        claim_token: Active occurrence claim UUID string.
        session_id: Orchestration Discussion session identifier.
        expected_workspace_id: Expected workspace identifier bound to the schedule.
        initially_reported_running: Whether RUNNING state was already persisted.
    Return:
        None.
    """
    reported_running = initially_reported_running
    poll_seconds = max(0.05, int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000)
    first_poll = True
    disc_app = ConsoleDiscussionApplication(orchestration_calling=orchestration_calling)
    while True:
        await asyncio.sleep(min(0.05, poll_seconds) if first_poll else poll_seconds)
        first_poll = False
        snap = await disc_app.read_session(session_id=session_id)
        if snap.session_id != session_id or snap.workspace_id != expected_workspace_id:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=session_id,
                error="Discussion source identity changed during monitoring",
            )
            return
        status_str = str(snap.status)
        if status_str == DiscussionStatusEnum.COMPLETED.value:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.COMPLETED,
                execution_id=session_id,
                error=None,
                result_summary=extract_discussion_result_summary(session_snapshot=snap),
            )
            return
        if status_str in {
            DiscussionStatusEnum.PARTIAL.value,
            DiscussionStatusEnum.UNAVAILABLE.value,
        }:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.FAILED,
                execution_id=session_id,
                error=f"Discussion ended as {status_str}",
            )
            return
        if not reported_running and status_str == DiscussionStatusEnum.RUNNING.value:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUNNING,
                execution_id=session_id,
                error=None,
            )
            reported_running = True


async def _run_reattached_discussion_task(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    session_id: str,
    expected_workspace_id: str | None,
    initially_reported_running: bool,
) -> None:
    """Monitor a re-attached running Discussion after Gateway restart and capture unexpected errors.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        occurrence_id: Re-attached occurrence identifier.
        claim_token: Persisted occurrence claim UUID string.
        session_id: Active Orchestration Discussion session identifier.
        expected_workspace_id: Expected workspace identifier bound to the schedule.
        initially_reported_running: Whether occurrence was already marked RUNNING.
    Return:
        None.
    """
    try:
        await monitor_discussion_until_terminal(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            session_id=session_id,
            expected_workspace_id=expected_workspace_id,
            initially_reported_running=initially_reported_running,
        )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        _LOGGER.exception("Re-attached discussion monitor failed for %s", occurrence_id)
        await mark_interrupted_unknown(
            database=database,
            occurrence_id=occurrence_id,
            detail=str(error)[:500] or "Re-attached discussion monitor failed",
        )


async def _run_reattached_dag_task(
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
) -> None:
    """Monitor a re-attached active DAG run after Gateway restart and capture unexpected errors.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        workspace_id: Workspace UUID owning the DAG run.
        dag_run_id: Active Orchestration DAG run UUID.
        occurrence_id: Re-attached occurrence identifier.
        claim_token: Persisted occurrence claim UUID string.
        initial_run_state: Observed Orchestration DAG-run state.
        initial_driver_status: Observed driver status.
        initial_terminal_disposition: Observed terminal disposition.
        initial_terminal_summary: Observed terminal summary.
        initially_reported_running: Whether occurrence was already marked RUNNING.
        timeout_floor_seconds: Baseline observation timeout floor in seconds.
        max_tick_duration_seconds: Optional per-schedule hard runtime timebox in seconds.
    Return:
        None.
    """
    try:
        await monitor_scheduled_dag_until_terminal(
            database=database,
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            initial_run_state=initial_run_state,
            initial_driver_status=initial_driver_status,
            initial_terminal_disposition=initial_terminal_disposition,
            initial_terminal_summary=initial_terminal_summary,
            initially_reported_running=initially_reported_running,
            timeout_floor_seconds=timeout_floor_seconds,
            max_tick_duration_seconds=max_tick_duration_seconds,
        )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        _LOGGER.exception("Re-attached DAG monitor failed for %s", occurrence_id)
        await mark_interrupted_unknown(
            database=database,
            occurrence_id=occurrence_id,
            detail=str(error)[:500] or "Re-attached DAG monitor failed",
        )


async def reconcile_interrupted_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
    timeout_floor_seconds: float = 10.0,
    spawn_reattached: bool = True,
) -> dict[str, asyncio.Task[None]]:
    """Reconcile in-flight occurrences left unresolved by an earlier Gateway process.

    Active Discussion and DAG runs on Orchestration are re-attached to background monitor tasks
    instead of being downgraded to dispatch_unknown.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_caller_factory: Optional factory producing local-auth Orchestration callers.
        timeout_floor_seconds: Baseline runtime timeout floor for re-attached DAG monitors.
        spawn_reattached: When True, spawn background asyncio Tasks for still-active runs.
    Return:
        Mapping of occurrence_id to re-attached background asyncio.Task instances.
    """
    reattached: dict[str, asyncio.Task[None]] = {}
    async with database.create_session() as session:
        rows = list(
            await session.scalars(
                select(ScheduledOccurrenceORM).where(
                    ScheduledOccurrenceORM.status.in_(INTERRUPTED_OCCURRENCE_STATUSES)
                )
            )
        )
    if not rows:
        return reattached
    calling = orchestration_caller_factory() if orchestration_caller_factory is not None else None
    for row in rows:
        if row.execution_id is None or row.claim_token is None:
            await mark_interrupted_unknown(
                database=database,
                occurrence_id=row.occurrence_id,
                detail="Gateway restarted while dispatching scheduled execution",
            )
            continue
        try:
            action = _action_from_json(action_json=row.action_json)
            if isinstance(action, ScheduledChatAction):
                async with database.create_session() as session:
                    receipt = await session.get(ChatTurnReceiptORM, row.execution_id)
                if receipt is not None and receipt.execution_status == "completed":
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.COMPLETED,
                        execution_id=row.execution_id,
                        error=None,
                    )
                    continue
            elif isinstance(action, ScheduledDiscussionAction) and calling is not None:
                disc = await ConsoleDiscussionApplication(
                    orchestration_calling=calling
                ).read_session(session_id=row.execution_id)
                disc_status = str(disc.status)
                if disc_status == DiscussionStatusEnum.COMPLETED.value:
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.COMPLETED,
                        execution_id=row.execution_id,
                        error=None,
                        result_summary=extract_discussion_result_summary(session_snapshot=disc),
                    )
                    continue
                if disc_status in {
                    DiscussionStatusEnum.PARTIAL.value,
                    DiscussionStatusEnum.UNAVAILABLE.value,
                }:
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.FAILED,
                        execution_id=row.execution_id,
                        error=f"Discussion ended as {disc.status}",
                    )
                    continue
                if spawn_reattached and disc_status == DiscussionStatusEnum.RUNNING.value:
                    task_caller = (
                        orchestration_caller_factory()
                        if orchestration_caller_factory is not None
                        else calling
                    )
                    reattached[row.occurrence_id] = asyncio.create_task(
                        _run_reattached_discussion_task(
                            database=database,
                            orchestration_calling=task_caller,
                            occurrence_id=row.occurrence_id,
                            claim_token=row.claim_token,
                            session_id=row.execution_id,
                            expected_workspace_id=action.request.workspace_id,
                            initially_reported_running=(
                                row.status == ScheduleOccurrenceStatusEnum.RUNNING.value
                            ),
                        ),
                        name=f"schedule-reattach-disc-{row.occurrence_id}",
                    )
                    continue
            elif (
                isinstance(action, ScheduledDagAction)
                and calling is not None
                and row.workspace_id is not None
            ):
                inspected = await inspect_dag_run_with_backoff(
                    run_app=DagRunApplication(calling=calling),
                    workspace_id=UUID(row.workspace_id),
                    dag_run_id=UUID(row.execution_id),
                )
                resp = inspected.response
                if (
                    inspected.status_code == status.HTTP_200_OK
                    and inspected.body_kind is UpstreamReplyKind.RESULT
                    and "run" in resp
                ):
                    run_state = str(resp["run"]["state"])
                    raw_driver = resp["driverStatus"]
                    driver_status = str(raw_driver) if raw_driver is not None else None
                    raw_disp = resp["terminalDisposition"]
                    terminal_disposition = str(raw_disp) if raw_disp is not None else None
                    terminal_summary = resp["terminalSummary"]
                    esc_code, esc_summary = extract_inspection_escalation_details(response=resp)
                    quality = extract_inspection_settlement_quality(response=resp)
                    active_dag = (
                        run_state in _ACTIVE_DAG_STATES
                        and driver_status not in _HALTED_DRIVER_STATES
                    )
                    if not active_dag:
                        report_status, report_error = _resolve_terminal_report(
                            run_state=run_state,
                            driver_status=driver_status,
                            terminal_disposition=terminal_disposition,
                            escalation_reason_code=esc_code,
                            escalation_summary=esc_summary,
                            settlement_quality=quality,
                        )
                        if report_status in {
                            ScheduleReportStatusEnum.COMPLETED,
                            ScheduleReportStatusEnum.FAILED,
                            ScheduleReportStatusEnum.PARKED,
                        }:
                            summary = (
                                build_dag_result_summary(
                                    dag_run_id=row.execution_id,
                                    run_state=run_state,
                                    terminal_disposition=terminal_disposition,
                                    terminal_summary=terminal_summary,
                                )
                                if report_status == ScheduleReportStatusEnum.COMPLETED
                                else None
                            )
                            await report_occurrence_transition(
                                database=database,
                                orchestration_calling=calling,
                                occurrence_id=row.occurrence_id,
                                claim_token=row.claim_token,
                                report_status=report_status,
                                execution_id=row.execution_id,
                                error=report_error,
                                result_summary=summary,
                                settlement_quality=(
                                    quality
                                    if report_status == ScheduleReportStatusEnum.COMPLETED
                                    else None
                                ),
                            )
                            continue
                    if spawn_reattached and active_dag:
                        async with database.create_session() as sched_session:
                            sched_row = await sched_session.get(ScheduleORM, row.schedule_id)
                            max_tick_seconds = (
                                sched_row.max_tick_duration_seconds
                                if sched_row is not None
                                else None
                            )
                        task_caller = (
                            orchestration_caller_factory()
                            if orchestration_caller_factory is not None
                            else calling
                        )
                        reattached[row.occurrence_id] = asyncio.create_task(
                            _run_reattached_dag_task(
                                database=database,
                                orchestration_calling=task_caller,
                                workspace_id=UUID(row.workspace_id),
                                dag_run_id=UUID(row.execution_id),
                                occurrence_id=row.occurrence_id,
                                claim_token=row.claim_token,
                                initial_run_state=run_state,
                                initial_driver_status=driver_status,
                                initial_terminal_disposition=terminal_disposition,
                                initial_terminal_summary=terminal_summary,
                                initially_reported_running=(
                                    row.status == ScheduleOccurrenceStatusEnum.RUNNING.value
                                ),
                                timeout_floor_seconds=timeout_floor_seconds,
                                max_tick_duration_seconds=max_tick_seconds,
                            ),
                            name=f"schedule-reattach-dag-{row.occurrence_id}",
                        )
                        continue
        except BaseExcept, HTTPException, RuntimeError, ValueError, OSError:
            _LOGGER.warning("Could not read back interrupted occurrence %s", row.occurrence_id)
        await mark_interrupted_unknown(
            database=database,
            occurrence_id=row.occurrence_id,
            detail="Gateway restarted before scheduled source reached a terminal state",
        )
    return reattached


async def reattach_orphaned_running_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
    active_occurrence_ids: set[str],
    timeout_floor_seconds: float = 10.0,
) -> dict[str, asyncio.Task[None]]:
    """Attach live monitors to RUNNING/RUN_CREATED DAG occurrences missing an in-flight task.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_caller_factory: Optional factory producing local-auth Orchestration callers.
        active_occurrence_ids: Occurrence identifiers already monitored in this runner process.
        timeout_floor_seconds: Baseline runtime timeout floor for re-attached DAG monitors.
    Return:
        Mapping of newly re-attached occurrence_id to background asyncio.Task.
    """
    reattached: dict[str, asyncio.Task[None]] = {}
    if orchestration_caller_factory is None:
        return reattached
    query = select(ScheduledOccurrenceORM).where(
        ScheduledOccurrenceORM.status.in_(
            (
                ScheduleOccurrenceStatusEnum.RUNNING.value,
                ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
            )
        ),
        ScheduledOccurrenceORM.execution_id.is_not(None),
    )
    if active_occurrence_ids:
        query = query.where(ScheduledOccurrenceORM.occurrence_id.notin_(active_occurrence_ids))
    async with database.create_session() as session:
        rows = list(await session.scalars(query))
    if not rows:
        return reattached
    calling = orchestration_caller_factory()
    run_app = DagRunApplication(calling=calling)
    for row in rows:
        if row.execution_id is None or row.claim_token is None or row.workspace_id is None:
            continue
        try:
            action = _action_from_json(action_json=row.action_json)
            if not isinstance(action, ScheduledDagAction):
                continue
            inspected = await inspect_dag_run_with_backoff(
                run_app=run_app,
                workspace_id=UUID(row.workspace_id),
                dag_run_id=UUID(row.execution_id),
            )
            resp = inspected.response
            if (
                inspected.status_code != status.HTTP_200_OK
                or inspected.body_kind is not UpstreamReplyKind.RESULT
                or "run" not in resp
            ):
                continue
            run_state = str(resp["run"]["state"])
            raw_driver = resp["driverStatus"]
            driver_status = str(raw_driver) if raw_driver is not None else None
            raw_disp = resp["terminalDisposition"]
            terminal_disposition = str(raw_disp) if raw_disp is not None else None
            terminal_summary = resp["terminalSummary"]
            esc_code, esc_summary = extract_inspection_escalation_details(response=resp)
            quality = extract_inspection_settlement_quality(response=resp)
            active_dag = (
                run_state in _ACTIVE_DAG_STATES and driver_status not in _HALTED_DRIVER_STATES
            )
            if not active_dag:
                report_status, report_error = _resolve_terminal_report(
                    run_state=run_state,
                    driver_status=driver_status,
                    terminal_disposition=terminal_disposition,
                    escalation_reason_code=esc_code,
                    escalation_summary=esc_summary,
                    settlement_quality=quality,
                )
                if report_status in {
                    ScheduleReportStatusEnum.COMPLETED,
                    ScheduleReportStatusEnum.FAILED,
                    ScheduleReportStatusEnum.PARKED,
                }:
                    summary = (
                        build_dag_result_summary(
                            dag_run_id=row.execution_id,
                            run_state=run_state,
                            terminal_disposition=terminal_disposition,
                            terminal_summary=terminal_summary,
                        )
                        if report_status == ScheduleReportStatusEnum.COMPLETED
                        else None
                    )
                    await report_occurrence_transition(
                        database=database,
                        orchestration_calling=calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=report_status,
                        execution_id=row.execution_id,
                        error=report_error,
                        result_summary=summary,
                        settlement_quality=(
                            quality if report_status == ScheduleReportStatusEnum.COMPLETED else None
                        ),
                    )
                continue
            async with database.create_session() as sched_session:
                sched_row = await sched_session.get(ScheduleORM, row.schedule_id)
                max_tick_seconds = (
                    sched_row.max_tick_duration_seconds if sched_row is not None else None
                )
            reattached[row.occurrence_id] = asyncio.create_task(
                _run_reattached_dag_task(
                    database=database,
                    orchestration_calling=orchestration_caller_factory(),
                    workspace_id=UUID(row.workspace_id),
                    dag_run_id=UUID(row.execution_id),
                    occurrence_id=row.occurrence_id,
                    claim_token=row.claim_token,
                    initial_run_state=run_state,
                    initial_driver_status=driver_status,
                    initial_terminal_disposition=terminal_disposition,
                    initial_terminal_summary=terminal_summary,
                    initially_reported_running=(
                        row.status == ScheduleOccurrenceStatusEnum.RUNNING.value
                    ),
                    timeout_floor_seconds=timeout_floor_seconds,
                    max_tick_duration_seconds=max_tick_seconds,
                ),
                name=f"schedule-reattach-dag-{row.occurrence_id}",
            )
        except HTTPException as report_error:
            _LOGGER.warning(
                "Could not re-attach orphaned running occurrence %s after HTTP %s",
                row.occurrence_id,
                report_error.status_code,
            )
        except BaseExcept, RuntimeError, ValueError, OSError:
            _LOGGER.warning(
                "Could not re-attach orphaned running occurrence %s",
                row.occurrence_id,
            )
    return reattached
