"""Backend daemon executor and startup reconciler for scheduled Chat, Discussion, and Swarm runs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, update

from app.console.application.console_chat_app import run_chat_turn_with_database
from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_receipt_app import (
    claim_schedule_occurrence,
    report_schedule_occurrence,
)
from app.console.application.hub.console_scheduled_run_app import load_pending_occurrences
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.application.hub.schedule.console_schedule_swarm_executor import (
    execute_scheduled_swarm_on_backend,
)
from app.console.application.hub.schedule.console_schedule_swarm_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.database.console_chat_orm import ChatTurnReceiptORM
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceRequest,
    PendingScheduleRun,
    ReportScheduleOccurrenceRequest,
    ScheduledChatAction,
    ScheduledDiscussionAction,
    ScheduledSwarmAction,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.swarm.swarm_run_app import SwarmRunApplication
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.swarm_enums import SwarmRunStateEnum
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

_LOGGER = logging.getLogger(__name__)
_INTERRUPTED_STATUSES = (
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
)
_UNCERTAIN_CHAT_CODES = {
    ConsoleChatErrorCodeEnum.CLI_TIMEOUT.value,
    ConsoleChatErrorCodeEnum.CLI_ROUTE_UNAVAILABLE.value,
}


async def _report_occurrence(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling | None,
    occurrence_id: str,
    claim_token: str,
    report_status: ScheduleReportStatusEnum,
    execution_id: str | None,
    error: str | None,
) -> None:
    """Persist one occurrence receipt report inside a short DB transaction."""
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


async def _mark_interrupted_unknown(
    *,
    database: ConsoleDatabase,
    occurrence_id: str,
    detail: str,
) -> None:
    """Move an interrupted in-flight occurrence with no terminal source proof to dispatch_unknown."""
    now_ms = now_epoch_ms()
    async with database.create_session() as session:
        row = await session.get(ScheduledOccurrenceORM, occurrence_id)
        if row is None or row.status not in _INTERRUPTED_STATUSES:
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
        await session.commit()


async def _validate_optional_workspace_path(*, workspace_path: str | None) -> None:
    """Reject missing or invalid explicit workspace directories before execution."""
    if workspace_path is None or not workspace_path.strip():
        return
    resolved, path_error = await asyncio.to_thread(
        _resolve_explicit_workspace_root,
        path=Path(workspace_path.strip()),
    )
    if path_error is not None or resolved is None:
        raise ScheduleBlockedPreflightError(
            path_error or "Configured workspace directory is unavailable"
        )


def _merge_skills(
    *, base_skills: list[str] | tuple[str, ...], extra_skills: list[str]
) -> list[str]:
    """Merge action-level and schedule-package skill IDs while preserving order."""
    return list(
        dict.fromkeys(skill.strip() for skill in [*base_skills, *extra_skills] if skill.strip())
    )


async def _monitor_discussion_until_terminal(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    session_id: str,
    expected_workspace_id: str | None,
    initially_reported_running: bool,
) -> None:
    """Poll Orchestration Discussion session until it reaches a terminal outcome."""
    reported_running = initially_reported_running
    poll_seconds = max(0.05, int(ScheduleBudgetEnum.DISCUSSION_MONITOR_INTERVAL_MS) / 1000)
    first_poll = True
    while True:
        await asyncio.sleep(min(0.05, poll_seconds) if first_poll else poll_seconds)
        first_poll = False
        session_snapshot = await ConsoleDiscussionApplication(
            orchestration_calling=orchestration_calling
        ).read_session(session_id=session_id)
        if (
            session_snapshot.session_id != session_id
            or session_snapshot.workspace_id != expected_workspace_id
        ):
            await _report_occurrence(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=session_id,
                error="Discussion source identity changed during monitoring",
            )
            return
        status_str = str(session_snapshot.status)
        if status_str == DiscussionStatusEnum.COMPLETED.value:
            await _report_occurrence(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.COMPLETED,
                execution_id=session_id,
                error=None,
            )
            return
        if status_str in {
            DiscussionStatusEnum.PARTIAL.value,
            DiscussionStatusEnum.UNAVAILABLE.value,
        }:
            await _report_occurrence(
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
            await _report_occurrence(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUNNING,
                execution_id=session_id,
                error=None,
            )
            reported_running = True


async def _execute_claimed_chat(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling | None,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledChatAction,
) -> None:
    """Execute one claimed ScheduledChatAction via heterarchy-runner and record its receipt."""
    if action.request.workspace_id != pending.workspace_id:
        raise ScheduleBlockedPreflightError("Scheduled chat workspace does not match occurrence")
    await _validate_optional_workspace_path(workspace_path=action.request.workspace_path)
    merged_skills = _merge_skills(
        base_skills=action.request.attached_skills,
        extra_skills=pending.skill_ids,
    )
    chat_request = action.request.model_copy(update={"attached_skills": tuple(merged_skills)})
    response = await run_chat_turn_with_database(
        database=database,
        request=chat_request,
        runner_calling=runner_calling,
        runner_url=runtime_settings.runner_url,
        default_http_timeout_seconds=runtime_settings.http_timeout_seconds,
        orchestration_calling=orchestration_calling,
    )
    status_val = str(response.execution_status)
    code_val = str(response.error_code) if response.error_code is not None else None
    if (
        status_val == ConsoleChatExecutionStatusEnum.UNAVAILABLE.value
        or code_val in _UNCERTAIN_CHAT_CODES
    ):
        await _report_occurrence(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=pending.occurrence.occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
            execution_id=response.turn_id,
            error=code_val or f"Chat outcome is {status_val}",
        )
        return
    if status_val == ConsoleChatExecutionStatusEnum.COMPLETED.value and code_val is None:
        await _report_occurrence(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=pending.occurrence.occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.COMPLETED,
            execution_id=response.turn_id,
            error=None,
        )
        return
    await _report_occurrence(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=pending.occurrence.occurrence_id,
        claim_token=claim_token,
        report_status=ScheduleReportStatusEnum.FAILED,
        execution_id=response.turn_id,
        error=code_val or f"Chat ended as {status_val}",
    )


async def _execute_claimed_discussion(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    orchestration_calling: OrchestrationCalling,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledDiscussionAction,
) -> None:
    """Create and monitor one claimed ScheduledDiscussionAction on Orchestration."""
    if action.request.workspace_id != pending.workspace_id:
        raise ScheduleBlockedPreflightError(
            "Scheduled discussion workspace does not match occurrence"
        )
    await _validate_optional_workspace_path(workspace_path=action.request.workspace_path)
    merged_skills = _merge_skills(
        base_skills=action.request.attached_skills,
        extra_skills=pending.skill_ids,
    )
    disc_request = action.request.model_copy(
        update={
            "request_id": str(uuid4()),
            "attached_skills": tuple(merged_skills),
        }
    )
    async with database.create_session() as lookup_session:
        created = await ConsoleDiscussionApplication(
            orchestration_calling=orchestration_calling
        ).create_session(
            request=disc_request,
            global_skill_roots=tuple(runtime_settings.global_skill_roots),
            plugin_skill_roots=tuple(runtime_settings.plugin_skill_roots),
            session=lookup_session,
        )
    occurrence_id = pending.occurrence.occurrence_id
    await _report_occurrence(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=ScheduleReportStatusEnum.RUN_CREATED,
        execution_id=created.session_id,
        error=None,
    )
    status_str = str(created.status)
    if status_str == DiscussionStatusEnum.COMPLETED.value:
        await _report_occurrence(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.COMPLETED,
            execution_id=created.session_id,
            error=None,
        )
        return
    if status_str in {
        DiscussionStatusEnum.PARTIAL.value,
        DiscussionStatusEnum.UNAVAILABLE.value,
    }:
        await _report_occurrence(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.FAILED,
            execution_id=created.session_id,
            error=f"Discussion ended as {status_str}",
        )
        return
    reported_running = False
    if status_str == DiscussionStatusEnum.RUNNING.value:
        try:
            await _report_occurrence(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUNNING,
                execution_id=created.session_id,
                error=None,
            )
            reported_running = True
        except HTTPException:
            reported_running = False
    await _monitor_discussion_until_terminal(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        session_id=created.session_id,
        expected_workspace_id=action.request.workspace_id,
        initially_reported_running=reported_running,
    )


async def reconcile_interrupted_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
) -> None:
    """Reconcile in-flight occurrences left unresolved by an earlier Gateway process."""
    async with database.create_session() as session:
        rows = list(
            await session.scalars(
                select(ScheduledOccurrenceORM).where(
                    ScheduledOccurrenceORM.status.in_(_INTERRUPTED_STATUSES)
                )
            )
        )
    if not rows:
        return
    orchestration_calling = (
        orchestration_caller_factory() if orchestration_caller_factory is not None else None
    )
    for row in rows:
        if row.execution_id is None or row.claim_token is None:
            await _mark_interrupted_unknown(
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
                    await _report_occurrence(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.COMPLETED,
                        execution_id=row.execution_id,
                        error=None,
                    )
                    continue
            elif (
                isinstance(action, ScheduledDiscussionAction) and orchestration_calling is not None
            ):
                disc = await ConsoleDiscussionApplication(
                    orchestration_calling=orchestration_calling
                ).read_session(session_id=row.execution_id)
                if str(disc.status) == DiscussionStatusEnum.COMPLETED.value:
                    await _report_occurrence(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.COMPLETED,
                        execution_id=row.execution_id,
                        error=None,
                    )
                    continue
                if str(disc.status) in {
                    DiscussionStatusEnum.PARTIAL.value,
                    DiscussionStatusEnum.UNAVAILABLE.value,
                }:
                    await _report_occurrence(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=row.occurrence_id,
                        claim_token=row.claim_token,
                        report_status=ScheduleReportStatusEnum.FAILED,
                        execution_id=row.execution_id,
                        error=f"Discussion ended as {disc.status}",
                    )
                    continue
            elif (
                isinstance(action, ScheduledSwarmAction)
                and orchestration_calling is not None
                and row.workspace_id is not None
            ):
                inspected = await SwarmRunApplication(
                    calling=orchestration_calling
                ).inspect_swarm_run(
                    workspace_id=UUID(row.workspace_id),
                    swarm_run_id=UUID(row.execution_id),
                )
                inspected_response = inspected.response
                if (
                    inspected.status_code == 200
                    and inspected.body_kind is UpstreamReplyKind.RESULT
                    and "run" in inspected_response
                ):
                    run_state = inspected_response["run"]["state"]
                    if run_state in {
                        SwarmRunStateEnum.SETTLED.value,
                        SwarmRunStateEnum.CANDIDATE_READY.value,
                    }:
                        await _report_occurrence(
                            database=database,
                            orchestration_calling=orchestration_calling,
                            occurrence_id=row.occurrence_id,
                            claim_token=row.claim_token,
                            report_status=ScheduleReportStatusEnum.COMPLETED,
                            execution_id=row.execution_id,
                            error=None,
                        )
                        continue
                    if run_state == SwarmRunStateEnum.ABORTED.value:
                        await _report_occurrence(
                            database=database,
                            orchestration_calling=orchestration_calling,
                            occurrence_id=row.occurrence_id,
                            claim_token=row.claim_token,
                            report_status=ScheduleReportStatusEnum.FAILED,
                            execution_id=row.execution_id,
                            error="Swarm aborted",
                        )
                        continue
        except BaseExcept, RuntimeError, ValueError, OSError:
            _LOGGER.warning("Could not read back interrupted occurrence %s", row.occurrence_id)
        await _mark_interrupted_unknown(
            database=database,
            occurrence_id=row.occurrence_id,
            detail="Gateway restarted before scheduled source reached a terminal state",
        )


async def drain_pending_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    daemon_executor_id: UUID,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling | None,
    lock_registry: KeyedProjectLockRegistry | None,
    forge_caller_factory: Callable[[], ForgeCalling] | None,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
) -> int:
    """Claim and execute pending schedule occurrences directly on the Gateway daemon."""
    async with database.create_session() as session:
        pending_page = await load_pending_occurrences(
            session=session,
            limit=int(ScheduleBudgetEnum.PENDING_RUN_LIMIT),
        )
    executed = 0
    for pending in pending_page.runs:
        occurrence_id = pending.occurrence.occurrence_id
        async with database.create_session() as session:
            claim = await claim_schedule_occurrence(
                session=session,
                occurrence_id=occurrence_id,
                payload=ClaimScheduleOccurrenceRequest(executor_id=daemon_executor_id),
                now_ms=now_epoch_ms(),
            )
        if not claim.claimed or claim.claim_token is None or claim.action is None:
            continue
        executed += 1
        claim_token = claim.claim_token
        action = claim.action
        orchestration_calling = (
            orchestration_caller_factory() if orchestration_caller_factory is not None else None
        )
        try:
            if isinstance(action, ScheduledChatAction):
                if runner_calling is None:
                    raise ScheduleBlockedPreflightError("Runner caller is not configured")
                await _execute_claimed_chat(
                    database=database,
                    runtime_settings=runtime_settings,
                    runner_calling=runner_calling,
                    orchestration_calling=orchestration_calling,
                    pending=pending,
                    claim_token=claim_token,
                    action=action,
                )
            elif isinstance(action, ScheduledDiscussionAction):
                if orchestration_calling is None:
                    raise ScheduleBlockedPreflightError("Orchestration caller is not configured")
                await _execute_claimed_discussion(
                    database=database,
                    runtime_settings=runtime_settings,
                    orchestration_calling=orchestration_calling,
                    pending=pending,
                    claim_token=claim_token,
                    action=action,
                )
            elif isinstance(action, ScheduledSwarmAction):
                if (
                    orchestration_calling is None
                    or forge_caller_factory is None
                    or lock_registry is None
                ):
                    raise ScheduleBlockedPreflightError("Swarm schedule callers are not configured")
                async with database.create_session() as title_session:
                    sched_row = await title_session.get(ScheduleORM, pending.occurrence.schedule_id)
                    title = sched_row.title if sched_row is not None else "Scheduled Swarm"
                await execute_scheduled_swarm_on_backend(
                    database=database,
                    lock_registry=lock_registry,
                    forge_calling=forge_caller_factory(),
                    orchestration_calling=orchestration_calling,
                    occurrence_id=occurrence_id,
                    claim_token=claim_token,
                    title=title,
                    request=action.request,
                    skill_ids=pending.skill_ids,
                    timeout_floor_seconds=runtime_settings.http_timeout_seconds,
                )
        except ScheduleBlockedPreflightError as preflight_error:
            await _report_occurrence(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.BLOCKED,
                execution_id=None,
                error=str(preflight_error),
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            _LOGGER.exception("Daemon execution failed for schedule occurrence %s", occurrence_id)
            async with database.create_session() as inspect_session:
                current = await inspect_session.get(ScheduledOccurrenceORM, occurrence_id)
                recorded_id = current.execution_id if current is not None else None
                current_status = current.status if current is not None else ""
            if current_status in _INTERRUPTED_STATUSES:
                await _report_occurrence(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    occurrence_id=occurrence_id,
                    claim_token=claim_token,
                    report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                    execution_id=recorded_id,
                    error=str(error)[:500] or "Daemon schedule execution failed unexpectedly",
                )
    return executed
