"""Durable due-schedule admission and desktop executor claim queue projection."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.schedule.console_schedule_intent_app import (
    _preflight_schedule_skills,
    _schedule_action,
)
from app.console.application.hub.schedule.liveness.console_schedule_tier0_triage_app import (
    build_forced_full_audit_prompt,
    evaluate_tier0_tick,
)
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_not_found_error,
)
from app.console.schema.hub.console_schedule_schema import (
    PendingScheduleRun,
    PendingScheduleRunsResponse,
    ScheduledAction,
    ScheduledOccurrenceItem,
    ScheduleTrigger,
)
from app.console.utils.result_summary_utils import cut_with_mark
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleOnParkedPolicyEnum,
    ScheduleTier0PromptTagEnum,
)

_LOGGER = logging.getLogger(__name__)
_UNRESOLVED_STATUSES = (
    ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
    ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
)


def _validation_reason(*, error: HTTPException | ValueError | OSError) -> str:
    """Say why stored schedule data was refused, without repeating the stored values.

    Args:
        error: Error raised while validating or preflighting the stored data.
    Return:
        Field locations and messages for schema errors, otherwise the message of the error.
    """
    if isinstance(error, ValidationError):
        reason = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
    elif isinstance(error, HTTPException):
        reason = error.detail
    else:
        reason = str(error)
    return reason


def _occurrence_item(*, row: ScheduledOccurrenceORM) -> ScheduledOccurrenceItem:
    """Map one durable occurrence row to its strict public projection.

    Args:
        row: Persisted ScheduledOccurrenceORM row.
    Return:
        ScheduledOccurrenceItem representation; the summary is a preview, marked when cut.
    """
    result = ScheduledOccurrenceItem(
        occurrence_id=row.occurrence_id,
        schedule_id=row.schedule_id,
        trigger_key=row.trigger_key,
        due_at_ms=row.due_at_ms,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
        status=ScheduleOccurrenceStatusEnum(row.status),
        execution_kind=ScheduleExecutionKindEnum(row.execution_kind),
        execution_id=row.execution_id,
        error=row.error,
        result_summary=(
            cut_with_mark(
                text=row.result_summary,
                total_chars=len(row.result_summary),
                max_chars=int(ScheduleBudgetEnum.RESULT_SUMMARY_PREVIEW_MAX_CHARS),
            )
            if row.result_summary is not None
            else None
        ),
    )
    return result


async def block_waiting_occurrence(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    error: str,
    now_ms: int,
) -> None:
    """Record a proven pre-effect validation failure on a still-waiting row; no commit.

    Args:
        session: Open async console database session.
        row: Waiting ScheduledOccurrenceORM row that cannot be executed.
        error: Sanitized pre-effect block reason.
        now_ms: Current Unix epoch timestamp in milliseconds.
    """
    changed_id = await session.scalar(
        update(ScheduledOccurrenceORM)
        .where(
            ScheduledOccurrenceORM.occurrence_id == row.occurrence_id,
            ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
            ScheduledOccurrenceORM.revision == row.revision,
        )
        .values(
            status=ScheduleOccurrenceStatusEnum.BLOCKED.value,
            error=error[:1_000],
            updated_at_ms=now_ms,
            revision=ScheduledOccurrenceORM.revision + 1,
        )
        .returning(ScheduledOccurrenceORM.occurrence_id)
        .execution_options(synchronize_session=False)
    )
    schedule = await session.get(ScheduleORM, row.schedule_id) if changed_id is not None else None
    if schedule is not None:
        schedule.last_run_at_ms = now_ms
        schedule.last_run_status = ScheduleOccurrenceStatusEnum.BLOCKED.value
        schedule.updated_at_ms = now_ms


async def load_pending_occurrences(
    *,
    session: AsyncSession,
    limit: int,
    now_ms: int,
) -> PendingScheduleRunsResponse:
    """Return a bounded ordered page of unclaimed occurrences, blocking unreadable ones.

    Args:
        session: Open async console database session.
        limit: Maximum number of waiting occurrences to fetch.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        PendingScheduleRunsResponse containing waiting runs.
    """
    rows = await session.scalars(
        select(ScheduledOccurrenceORM)
        .join(
            ScheduleORM,
            ScheduleORM.schedule_id == ScheduledOccurrenceORM.schedule_id,
        )
        .where(ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value)
        .where(
            ScheduleORM.enabled.is_(True),
            ScheduleORM.approval_state == ScheduleApprovalStateEnum.APPROVED.value,
            ScheduleORM.trigger_json.is_not(None),
            ScheduleORM.action_json.is_not(None),
        )
        .order_by(
            ScheduledOccurrenceORM.due_at_ms.asc(), ScheduledOccurrenceORM.occurrence_id.asc()
        )
        .limit(limit)
    )
    pending: list[PendingScheduleRun] = []
    for row in rows:
        try:
            run = PendingScheduleRun(
                occurrence=_occurrence_item(row=row),
                action=TypeAdapter(ScheduledAction).validate_json(row.action_json),
                workspace_id=row.workspace_id,
                workspace_name=row.workspace_name,
                prompt_text=row.prompt_text,
                skill_ids=list(row.skill_ids_json),
            )
        except ValidationError as error:
            reason = _validation_reason(error=error)
            _LOGGER.warning(
                "Blocking invalid pending schedule occurrence %s: %s", row.occurrence_id, reason
            )
            await block_waiting_occurrence(
                session=session,
                row=row,
                error=f"Stored schedule occurrence failed validation: {reason}",
                now_ms=now_ms,
            )
            continue
        pending.append(run)
    await session.commit()
    result = PendingScheduleRunsResponse(runs=pending)
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class _OccurrencePlan:
    """Status and content the next occurrence of a due schedule is admitted with."""

    status: ScheduleOccurrenceStatusEnum
    error: str | None
    prompt_text: str
    result_summary: str | None
    safe_mode_tick: bool
    tier0_tick_count: int


def _refused_occurrence(
    *, schedule: ScheduleORM, status: ScheduleOccurrenceStatusEnum, error: str
) -> _OccurrencePlan:
    """Plan an occurrence that is recorded but never executed."""
    return _OccurrencePlan(
        status=status,
        error=error,
        prompt_text=schedule.prompt_text,
        result_summary=None,
        safe_mode_tick=False,
        tier0_tick_count=schedule.tier0_tick_count,
    )


def _plan_occurrence(
    *,
    schedule: ScheduleORM,
    has_unresolved: bool,
    has_parked: bool,
    skill_error: str | None,
) -> _OccurrencePlan:
    """Decide whether a due tick is skipped, blocked, settled at zero cost, or executed."""
    skipped = ScheduleOccurrenceStatusEnum.SKIPPED
    if schedule.circuit_open_at_ms is not None:
        return _refused_occurrence(
            schedule=schedule,
            status=skipped,
            error="Schedule circuit breaker is open; resolve an occurrence to resume",
        )
    if has_unresolved:
        return _refused_occurrence(
            schedule=schedule, status=skipped, error="Previous occurrence is still unresolved"
        )
    if has_parked and schedule.on_parked == ScheduleOnParkedPolicyEnum.SKIP.value:
        return _refused_occurrence(
            schedule=schedule,
            status=skipped,
            error="Previous occurrence is parked awaiting review",
        )
    if skill_error is not None:
        return _refused_occurrence(
            schedule=schedule, status=ScheduleOccurrenceStatusEnum.BLOCKED, error=skill_error
        )
    tick_count = schedule.tier0_tick_count + 1
    decision = evaluate_tier0_tick(
        schedule=schedule, next_tick_count=tick_count, has_active_escalation=has_parked
    )
    if decision.skip_zero_cost:
        return _OccurrencePlan(
            status=ScheduleOccurrenceStatusEnum.COMPLETED,
            error=None,
            prompt_text=schedule.prompt_text,
            result_summary=(
                f"{ScheduleTier0PromptTagEnum.ZERO_COST_SKIP.value} "
                "All 1h/24h/7d deltas below threshold; 0 LLM cost"
            ),
            safe_mode_tick=False,
            tier0_tick_count=tick_count,
        )
    return _OccurrencePlan(
        status=ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR,
        error=None,
        prompt_text=(
            build_forced_full_audit_prompt(base_text=schedule.prompt_text)
            if decision.forced_full_audit
            else schedule.prompt_text
        ),
        result_summary=None,
        safe_mode_tick=(
            has_parked and schedule.on_parked == ScheduleOnParkedPolicyEnum.SAFE_MODE_TICK.value
        ),
        tier0_tick_count=tick_count,
    )


async def admit_due_schedule_occurrences(
    *,
    session: AsyncSession,
    now_ms: int,
    limit: int,
) -> int:
    """Coalesce due schedules and skip ticks while an earlier occurrence is unresolved.

    Args:
        session: Open async console database session.
        now_ms: Current Unix epoch timestamp in milliseconds.
        limit: Maximum number of due schedules to process in one tick.
    Return:
        Count of newly admitted occurrence rows.
    """
    due_schedules = await session.scalars(
        select(ScheduleORM)
        .where(
            ScheduleORM.enabled.is_(True),
            ScheduleORM.approval_state == ScheduleApprovalStateEnum.APPROVED.value,
            ScheduleORM.trigger_json.is_not(None),
            ScheduleORM.action_json.is_not(None),
            ScheduleORM.next_run_at_ms.is_not(None),
            ScheduleORM.next_run_at_ms <= now_ms,
        )
        .order_by(ScheduleORM.next_run_at_ms.asc(), ScheduleORM.schedule_id.asc())
        .limit(limit)
    )
    admitted = 0
    for schedule in list(due_schedules):
        due_at_ms = schedule.next_run_at_ms
        if due_at_ms is None or schedule.trigger_json is None or schedule.action_json is None:
            continue
        try:
            trigger = TypeAdapter(ScheduleTrigger).validate_json(schedule.trigger_json)
            action = _schedule_action(schedule=schedule)
            skill_ids, skill_error = await _preflight_schedule_skills(
                session=session,
                schedule=schedule,
                action=action,
            )
            if trigger.kind == "once":
                next_run_at_ms = None
            else:
                next_run_at_ms = next_cron_run_at_ms(
                    expression=trigger.cron_expression,
                    timezone=trigger.timezone,
                    after_ms=now_ms,
                )
        except (HTTPException, ValidationError, ValueError, OSError) as error:
            reason = _validation_reason(error=error)
            _LOGGER.warning("Disabling invalid schedule %s: %s", schedule.schedule_id, reason)
            await _disable_invalid_schedule(
                session=session,
                schedule=schedule,
                due_at_ms=due_at_ms,
                now_ms=now_ms,
                detail=f"Stored schedule configuration failed validation: {reason}",
            )
            continue
        changed_id = await session.scalar(
            update(ScheduleORM)
            .where(
                ScheduleORM.schedule_id == schedule.schedule_id,
                ScheduleORM.admission_revision == schedule.admission_revision,
                ScheduleORM.next_run_at_ms == due_at_ms,
            )
            .values(
                next_run_at_ms=next_run_at_ms,
                admission_revision=ScheduleORM.admission_revision + 1,
            )
            .returning(ScheduleORM.schedule_id)
            .execution_options(synchronize_session=False)
        )
        if changed_id is None:
            continue
        unresolved_id = await session.scalar(
            select(ScheduledOccurrenceORM.occurrence_id)
            .where(
                ScheduledOccurrenceORM.schedule_id == schedule.schedule_id,
                ScheduledOccurrenceORM.status.in_(_UNRESOLVED_STATUSES),
            )
            .limit(1)
        )
        parked_id = await session.scalar(
            select(ScheduledOccurrenceORM.occurrence_id)
            .where(
                ScheduledOccurrenceORM.schedule_id == schedule.schedule_id,
                ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.PARKED.value,
            )
            .limit(1)
        )
        plan = _plan_occurrence(
            schedule=schedule,
            has_unresolved=unresolved_id is not None,
            has_parked=parked_id is not None,
            skill_error=skill_error,
        )
        occurrence = ScheduledOccurrenceORM(
            occurrence_id=f"occ-{uuid4().hex}",
            schedule_id=schedule.schedule_id,
            trigger_key=f"due:{due_at_ms}",
            action_json=schedule.action_json,
            workspace_id=schedule.workspace_id,
            workspace_name=schedule.workspace_name,
            prompt_text=plan.prompt_text,
            skill_ids_json=skill_ids,
            execution_kind=action.kind,
            status=plan.status.value,
            due_at_ms=due_at_ms,
            created_at_ms=now_ms,
            updated_at_ms=now_ms,
            revision=1,
            executor_id=None,
            claim_token=None,
            dispatch_started_at_ms=None,
            execution_id=None,
            error=plan.error,
            result_summary=plan.result_summary,
            safe_mode_tick=plan.safe_mode_tick,
        )
        session.add(occurrence)
        schedule_values: dict[str, int | str | None] = {
            "last_run_at_ms": now_ms,
            "last_run_status": plan.status.value,
            "updated_at_ms": now_ms,
            "tier0_tick_count": plan.tier0_tick_count,
        }
        if plan.status is ScheduleOccurrenceStatusEnum.COMPLETED:
            schedule_values |= {
                "last_healthy_at_ms": now_ms,
                "deadman_alerted_at_ms": None,
                "consecutive_failures": 0,
                "consecutive_degraded_count": 0,
            }
        await session.execute(
            update(ScheduleORM)
            .where(ScheduleORM.schedule_id == schedule.schedule_id)
            .values(schedule_values)
            .execution_options(synchronize_session=False)
        )
        admitted += 1
    await session.commit()
    return admitted


async def _disable_invalid_schedule(
    *,
    session: AsyncSession,
    schedule: ScheduleORM,
    due_at_ms: int,
    now_ms: int,
    detail: str,
) -> None:
    """Stop a corrupted or no-longer-valid intent from poisoning every timer tick.

    Args:
        session: Open async console database session.
        schedule: ScheduleORM row whose stored configuration failed validation.
        due_at_ms: Observed next_run_at_ms value guarded by CAS.
        now_ms: Current Unix epoch timestamp in milliseconds.
        detail: Sanitized diagnostic reason recorded in last_run_status.
    """
    await session.scalar(
        update(ScheduleORM)
        .where(
            ScheduleORM.schedule_id == schedule.schedule_id,
            ScheduleORM.admission_revision == schedule.admission_revision,
            ScheduleORM.next_run_at_ms == due_at_ms,
        )
        .values(
            enabled=False,
            next_run_at_ms=None,
            admission_revision=ScheduleORM.admission_revision + 1,
            last_run_at_ms=now_ms,
            last_run_status=f"blocked_invalid_schedule: {detail[:700]}",
        )
        .returning(ScheduleORM.schedule_id)
        .execution_options(synchronize_session=False)
    )


async def clear_prelaunch_unresolved_occurrences(
    *,
    session: AsyncSession,
    schedule_id: str,
    now_ms: int,
) -> int:
    """Resolve stuck pre-launch dispatch_unknown occurrences that never created an upstream run.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        Number of pre-launch unresolved occurrence rows transitioned to failed.
    """
    cleared_ids = list(
        await session.scalars(
            update(ScheduledOccurrenceORM)
            .where(
                ScheduledOccurrenceORM.schedule_id == schedule_id,
                ScheduledOccurrenceORM.status
                == ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                ScheduledOccurrenceORM.execution_id.is_(None),
            )
            .values(
                status=ScheduleOccurrenceStatusEnum.FAILED.value,
                updated_at_ms=now_ms,
                revision=ScheduledOccurrenceORM.revision + 1,
            )
            .returning(ScheduledOccurrenceORM.occurrence_id)
            .execution_options(synchronize_session=False)
        )
    )
    return len(cleared_ids)


async def create_manual_occurrence(
    *,
    session: AsyncSession,
    schedule_id: str,
    request_id: UUID,
    now_ms: int,
) -> ScheduledOccurrenceItem:
    """Replay a matching request or admit a run only without an unresolved predecessor.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
        request_id: Client-supplied idempotent manual execution UUID.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        Admitted or replayed ScheduledOccurrenceItem.
    """
    schedule = await session.get(ScheduleORM, schedule_id)
    if schedule is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    if schedule.trigger_json is None or schedule.action_json is None:
        raise console_conflict_error(
            message="Legacy schedule intent is inactive and must be recreated"
        )
    lock_id = await session.scalar(
        update(ScheduleORM)
        .where(ScheduleORM.schedule_id == schedule_id)
        .values(admission_revision=ScheduleORM.admission_revision + 1)
        .returning(ScheduleORM.schedule_id)
        .execution_options(synchronize_session=False)
    )
    if lock_id is None:
        raise console_conflict_error(message="Schedule configuration changed; reload and retry")
    schedule = await session.get(ScheduleORM, schedule_id, populate_existing=True)
    if schedule is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    if schedule.trigger_json is None or schedule.action_json is None:
        raise console_conflict_error(
            message="Legacy schedule intent is inactive and must be recreated"
        )
    if schedule.approval_state != ScheduleApprovalStateEnum.APPROVED.value:
        raise console_conflict_error(
            message="Schedules awaiting CEO approval or rejected cannot be run manually"
        )
    if not schedule.enabled:
        raise console_conflict_error(message="Paused schedules cannot be run manually")
    trigger_key = f"manual:{request_id}"
    existing = await session.scalar(
        select(ScheduledOccurrenceORM).where(
            ScheduledOccurrenceORM.schedule_id == schedule_id,
            ScheduledOccurrenceORM.trigger_key == trigger_key,
        )
    )
    if existing is not None:
        await session.commit()
        return _occurrence_item(row=existing)
    await clear_prelaunch_unresolved_occurrences(
        session=session,
        schedule_id=schedule_id,
        now_ms=now_ms,
    )
    unresolved_id = await session.scalar(
        select(ScheduledOccurrenceORM.occurrence_id)
        .where(
            ScheduledOccurrenceORM.schedule_id == schedule_id,
            ScheduledOccurrenceORM.status.in_(_UNRESOLVED_STATUSES),
        )
        .limit(1)
    )
    if schedule.circuit_open_at_ms is not None:
        raise console_conflict_error(
            message="Schedule circuit breaker is open; resolve an occurrence to resume"
        )
    if unresolved_id is not None:
        raise console_conflict_error(message="A previous schedule occurrence is still unresolved")
    parked_id = await session.scalar(
        select(ScheduledOccurrenceORM.occurrence_id)
        .where(
            ScheduledOccurrenceORM.schedule_id == schedule_id,
            ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.PARKED.value,
        )
        .limit(1)
    )
    safe_mode_tick = (
        parked_id is not None
        and schedule.on_parked == ScheduleOnParkedPolicyEnum.SAFE_MODE_TICK.value
    )
    action = _schedule_action(schedule=schedule)
    occurrence = ScheduledOccurrenceORM(
        occurrence_id=f"occ-{uuid4().hex}",
        schedule_id=schedule_id,
        trigger_key=trigger_key,
        action_json=schedule.action_json,
        workspace_id=schedule.workspace_id,
        workspace_name=schedule.workspace_name,
        prompt_text=schedule.prompt_text,
        skill_ids_json=list(schedule.skill_ids_json),
        execution_kind=action.kind,
        status=ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
        due_at_ms=now_ms,
        created_at_ms=now_ms,
        updated_at_ms=now_ms,
        executor_id=None,
        claim_token=None,
        dispatch_started_at_ms=None,
        revision=1,
        execution_id=None,
        error=None,
        result_summary=None,
        safe_mode_tick=safe_mode_tick,
    )
    session.add(occurrence)
    schedule.last_run_at_ms = now_ms
    schedule.last_run_status = ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
    schedule.updated_at_ms = now_ms
    await session.commit()
    result = _occurrence_item(row=occurrence)
    return result
