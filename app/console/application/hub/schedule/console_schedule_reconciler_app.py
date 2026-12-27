"""Startup reconciliation and background monitor re-attachment for interrupted occurrences."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    extract_discussion_result_summary,
    report_occurrence_transition,
)
from app.console.application.hub.schedule.console_schedule_dag_monitor_app import (
    ACTIVE_DAG_STATES,
    HALTED_DRIVER_STATES,
    _resolve_terminal_report,
    build_dag_result_summary,
    extract_inspection_escalation_details,
    extract_inspection_settlement_quality,
    inspect_dag_run_with_backoff,
    monitor_scheduled_dag_until_terminal,
    read_with_poll_backoff,
    report_running_once,
    scheduled_run_max_runtime_seconds,
)
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.database.console_chat_orm import ChatTurnReceiptORM
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.discussion.console_discussion_schema import DiscussionSessionResponse
from app.console.schema.hub.console_schedule_schema import (
    ScheduledChatAction,
    ScheduledDagAction,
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

_LOGGER = logging.getLogger(__name__)
_STOP_RETRY_SECONDS = int(ScheduleBudgetEnum.DISCUSSION_STOP_RETRY_INTERVAL_MS) / 1000
type OccurrenceTaskTracker = Callable[[str, asyncio.Task[None]], None]
INTERRUPTED_OCCURRENCE_STATUSES: tuple[str, ...] = (
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
)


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


async def report_discussion_if_terminal(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    snapshot: DiscussionSessionResponse,
) -> bool:
    """Persist the occurrence outcome when its Discussion has ended; True means it was reported."""
    session_status = str(snapshot.status)
    completed = session_status == DiscussionStatusEnum.COMPLETED.value
    if not completed and session_status not in {
        DiscussionStatusEnum.PARTIAL.value,
        DiscussionStatusEnum.UNAVAILABLE.value,
    }:
        return False
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=(
            ScheduleReportStatusEnum.COMPLETED if completed else ScheduleReportStatusEnum.FAILED
        ),
        execution_id=snapshot.session_id,
        error=None if completed else f"Discussion ended as {session_status}",
        result_summary=(
            extract_discussion_result_summary(session_snapshot=snapshot) if completed else None
        ),
        settlement_quality=None,
    )
    return True


async def _stop_overdue_discussion(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    disc_app: ConsoleDiscussionApplication,
    occurrence_id: str,
    claim_token: str,
    session_id: str,
) -> bool:
    """Stop an overdue Discussion and report FAILED, or COMPLETED when it ended just in time.

    False means that the stop failed and nothing was reported, so the caller must poll again.
    """
    try:
        stopped = await disc_app.stop_session(session_id=session_id)
    except (BaseExcept, HTTPException, OSError, RuntimeError) as error:
        _LOGGER.warning(
            "Stop of overdue Discussion %s failed and will be repeated: %r", session_id, error
        )
        return False
    if str(stopped.status) == DiscussionStatusEnum.COMPLETED.value:
        completed = await report_discussion_if_terminal(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            snapshot=stopped,
        )
        return completed
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=ScheduleReportStatusEnum.FAILED,
        execution_id=session_id,
        error="Scheduled Discussion exceeded max tick duration and was stopped",
        result_summary=None,
        settlement_quality=None,
    )
    return True


async def monitor_discussion_until_terminal(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    session_id: str,
    expected_workspace_id: str | None,
    initially_reported_running: bool,
    timeout_floor_seconds: float,
    max_tick_duration_seconds: int | None,
) -> None:
    """Poll the status of one Discussion until it ends, reporting RUNNING once along the way.

    A changed session or workspace identity ends monitoring as DISPATCH_UNKNOWN; a Discussion
    past its runtime cap is stopped and reported as FAILED. A failed stop is repeated every
    ``_STOP_RETRY_SECONDS`` without a limit, because giving up would leave it running.
    """
    # As for DAG runs, the cap counts from the start of this monitor: a Gateway restart restarts it.
    deadline = time.monotonic() + scheduled_run_max_runtime_seconds(
        timeout_floor_seconds=timeout_floor_seconds,
        max_tick_duration_seconds=max_tick_duration_seconds,
    )
    reported_running = initially_reported_running
    poll_seconds = max(0.05, int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000)
    first_poll = True
    disc_app = ConsoleDiscussionApplication(orchestration_calling=orchestration_calling)
    while True:
        await asyncio.sleep(min(0.05, poll_seconds) if first_poll else poll_seconds)
        first_poll = False
        # No deadline here: an overdue Discussion still needs the full backoff to reach the stop.
        polled = await read_with_poll_backoff(
            read=lambda: disc_app.read_session_status(session_id=session_id), deadline=None
        )
        running = str(polled.status) == DiscussionStatusEnum.RUNNING.value
        if not running:
            # The status is only a hint: the outcome comes from the whole session.
            snap = await read_with_poll_backoff(
                read=lambda: disc_app.read_session(session_id=session_id), deadline=None
            )
            if snap.session_id != session_id or snap.workspace_id != expected_workspace_id:
                await report_occurrence_transition(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    occurrence_id=occurrence_id,
                    claim_token=claim_token,
                    report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                    execution_id=session_id,
                    error="Discussion source identity changed during monitoring",
                    result_summary=None,
                    settlement_quality=None,
                )
                return
            if await report_discussion_if_terminal(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                snapshot=snap,
            ):
                return
        if time.monotonic() >= deadline:
            if await _stop_overdue_discussion(
                database=database,
                orchestration_calling=orchestration_calling,
                disc_app=disc_app,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                session_id=session_id,
            ):
                return
            deadline = time.monotonic() + _STOP_RETRY_SECONDS
        if not reported_running and running:
            await report_running_once(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                execution_id=session_id,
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
    timeout_floor_seconds: float,
    max_tick_duration_seconds: int | None,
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
        timeout_floor_seconds: Baseline observation timeout floor in seconds.
        max_tick_duration_seconds: Optional per-schedule hard runtime timebox in seconds.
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
            timeout_floor_seconds=timeout_floor_seconds,
            max_tick_duration_seconds=max_tick_duration_seconds,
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
    max_tick_duration_seconds: int | None,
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


async def _load_max_tick_duration(
    *, database: ConsoleDatabase, row: ScheduledOccurrenceORM
) -> int | None:
    """Read the runtime timebox of the schedule that owns an occurrence."""
    async with database.create_session() as session:
        schedule = await session.get(ScheduleORM, row.schedule_id)
    return schedule.max_tick_duration_seconds if schedule is not None else None


async def _settle_or_reattach_dag(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    row: ScheduledOccurrenceORM,
    workspace_id: UUID,
    execution_id: str,
    claim_token: str,
    timeout_floor_seconds: float,
    track_task: OccurrenceTaskTracker,
) -> bool:
    """Report a finished DAG run, or start a monitor for one that is still active.

    Return:
        False when Orchestration gave no usable outcome, so the caller decides the occurrence.
    """
    dag_run_id = UUID(execution_id)
    inspected = await inspect_dag_run_with_backoff(
        run_app=DagRunApplication(calling=orchestration_calling),
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        deadline=None,
    )
    resp = inspected.response
    if (
        inspected.status_code != status.HTTP_200_OK
        or inspected.body_kind is not UpstreamReplyKind.RESULT
        or "run" not in resp
    ):
        return False
    run_state = str(resp["run"]["state"])
    raw_driver = resp["driverStatus"]
    driver_status = str(raw_driver) if raw_driver is not None else None
    raw_disp = resp["terminalDisposition"]
    terminal_disposition = str(raw_disp) if raw_disp is not None else None
    terminal_summary = resp["terminalSummary"]
    if run_state in ACTIVE_DAG_STATES and driver_status not in HALTED_DRIVER_STATES:
        max_tick_duration_seconds = await _load_max_tick_duration(database=database, row=row)
        track_task(
            row.occurrence_id,
            asyncio.create_task(
                _run_reattached_dag_task(
                    database=database,
                    orchestration_calling=orchestration_caller_factory(),
                    workspace_id=workspace_id,
                    dag_run_id=dag_run_id,
                    occurrence_id=row.occurrence_id,
                    claim_token=claim_token,
                    initial_run_state=run_state,
                    initial_driver_status=driver_status,
                    initial_terminal_disposition=terminal_disposition,
                    initial_terminal_summary=terminal_summary,
                    initially_reported_running=(
                        row.status == ScheduleOccurrenceStatusEnum.RUNNING.value
                    ),
                    timeout_floor_seconds=timeout_floor_seconds,
                    max_tick_duration_seconds=max_tick_duration_seconds,
                ),
                name=f"schedule-reattach-dag-{row.occurrence_id}",
            ),
        )
        return True
    esc_code, esc_summary = extract_inspection_escalation_details(response=resp)
    quality = extract_inspection_settlement_quality(response=resp)
    report_status, report_error = _resolve_terminal_report(
        run_state=run_state,
        driver_status=driver_status,
        terminal_disposition=terminal_disposition,
        escalation_reason_code=esc_code,
        escalation_summary=esc_summary,
        settlement_quality=quality,
    )
    if report_status not in {
        ScheduleReportStatusEnum.COMPLETED,
        ScheduleReportStatusEnum.FAILED,
        ScheduleReportStatusEnum.PARKED,
    }:
        return False
    completed = report_status == ScheduleReportStatusEnum.COMPLETED
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=row.occurrence_id,
        claim_token=claim_token,
        report_status=report_status,
        execution_id=execution_id,
        error=report_error,
        result_summary=(
            build_dag_result_summary(
                dag_run_id=execution_id,
                run_state=run_state,
                terminal_disposition=terminal_disposition,
                terminal_summary=terminal_summary,
            )
            if completed
            else None
        ),
        settlement_quality=quality if completed else None,
    )
    return True


async def _settle_or_reattach_occurrence(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    row: ScheduledOccurrenceORM,
    execution_id: str,
    claim_token: str,
    timeout_floor_seconds: float,
    track_task: OccurrenceTaskTracker,
) -> bool:
    """Resolve one interrupted occurrence from its Chat, Discussion, or DAG source.

    Return:
        False when the source gives no usable outcome.
    """
    action = _action_from_json(action_json=row.action_json)
    if isinstance(action, ScheduledDagAction):
        if row.workspace_id is None:
            return False
        return await _settle_or_reattach_dag(
            database=database,
            orchestration_calling=orchestration_calling,
            orchestration_caller_factory=orchestration_caller_factory,
            row=row,
            workspace_id=UUID(row.workspace_id),
            execution_id=execution_id,
            claim_token=claim_token,
            timeout_floor_seconds=timeout_floor_seconds,
            track_task=track_task,
        )
    if isinstance(action, ScheduledChatAction):
        async with database.create_session() as session:
            receipt = await session.get(ChatTurnReceiptORM, execution_id)
        if receipt is None or receipt.execution_status != "completed":
            return False
        await report_occurrence_transition(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=row.occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.COMPLETED,
            execution_id=execution_id,
            error=None,
            result_summary=None,
            settlement_quality=None,
        )
        return True
    snapshot = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).read_session(session_id=execution_id)
    if await report_discussion_if_terminal(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=row.occurrence_id,
        claim_token=claim_token,
        snapshot=snapshot,
    ):
        return True
    if str(snapshot.status) != DiscussionStatusEnum.RUNNING.value:
        return False
    max_tick_duration_seconds = await _load_max_tick_duration(database=database, row=row)
    track_task(
        row.occurrence_id,
        asyncio.create_task(
            _run_reattached_discussion_task(
                database=database,
                orchestration_calling=orchestration_caller_factory(),
                occurrence_id=row.occurrence_id,
                claim_token=claim_token,
                session_id=execution_id,
                expected_workspace_id=action.request.workspace_id,
                initially_reported_running=(
                    row.status == ScheduleOccurrenceStatusEnum.RUNNING.value
                ),
                timeout_floor_seconds=timeout_floor_seconds,
                max_tick_duration_seconds=max_tick_duration_seconds,
            ),
            name=f"schedule-reattach-disc-{row.occurrence_id}",
        ),
    )
    return True


async def reconcile_interrupted_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    active_occurrence_ids: set[str],
    timeout_floor_seconds: float,
    track_task: OccurrenceTaskTracker,
) -> None:
    """Settle or re-attach occurrences an earlier Gateway process left in flight.

    Occurrences whose source gives no usable outcome become dispatch_unknown.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_caller_factory: Factory producing local-auth Orchestration callers.
        active_occurrence_ids: Occurrences this process already monitors after a partial attempt.
        timeout_floor_seconds: Baseline runtime timeout floor for re-attached DAG monitors.
        track_task: Receives each monitor task as soon as it exists.
    """
    async with database.create_session() as session:
        rows = list(
            await session.scalars(
                select(ScheduledOccurrenceORM).where(
                    ScheduledOccurrenceORM.status.in_(INTERRUPTED_OCCURRENCE_STATUSES)
                )
            )
        )
    if not rows:
        return
    calling = orchestration_caller_factory()
    for row in rows:
        if row.occurrence_id in active_occurrence_ids:
            continue
        if row.execution_id is None or row.claim_token is None:
            await mark_interrupted_unknown(
                database=database,
                occurrence_id=row.occurrence_id,
                detail="Gateway restarted while dispatching scheduled execution",
            )
            continue
        try:
            if await _settle_or_reattach_occurrence(
                database=database,
                orchestration_calling=calling,
                orchestration_caller_factory=orchestration_caller_factory,
                row=row,
                execution_id=row.execution_id,
                claim_token=row.claim_token,
                timeout_floor_seconds=timeout_floor_seconds,
                track_task=track_task,
            ):
                continue
        except BaseExcept, HTTPException, RuntimeError, ValueError, OSError:
            _LOGGER.warning("Could not read back interrupted occurrence %s", row.occurrence_id)
        await mark_interrupted_unknown(
            database=database,
            occurrence_id=row.occurrence_id,
            detail="Gateway restarted before scheduled source reached a terminal state",
        )


async def reattach_orphaned_running_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    active_occurrence_ids: set[str],
    timeout_floor_seconds: float,
    track_task: OccurrenceTaskTracker,
) -> None:
    """Settle or re-attach RUNNING/RUN_CREATED DAG occurrences that no local task monitors.

    Unusable outcomes are left untouched for the next tick.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_caller_factory: Factory producing local-auth Orchestration callers.
        active_occurrence_ids: Occurrences already monitored in this process.
        timeout_floor_seconds: Baseline runtime timeout floor for re-attached DAG monitors.
        track_task: Receives each monitor task as soon as it exists.
    """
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
        return
    calling = orchestration_caller_factory()
    for row in rows:
        if row.execution_id is None or row.claim_token is None or row.workspace_id is None:
            continue
        try:
            if not isinstance(_action_from_json(action_json=row.action_json), ScheduledDagAction):
                continue
            await _settle_or_reattach_dag(
                database=database,
                orchestration_calling=calling,
                orchestration_caller_factory=orchestration_caller_factory,
                row=row,
                workspace_id=UUID(row.workspace_id),
                execution_id=row.execution_id,
                claim_token=row.claim_token,
                timeout_floor_seconds=timeout_floor_seconds,
                track_task=track_task,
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
