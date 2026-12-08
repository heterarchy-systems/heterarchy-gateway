"""Durable due-schedule admission and desktop executor claim queue projection."""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.schedule.console_schedule_intent_app import (
    _preflight_schedule_skills,
    _schedule_action,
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
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
)

_UNRESOLVED_STATUSES = (
    ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
)
_MANUAL_UNRESOLVED_STATUSES = (
    *_UNRESOLVED_STATUSES,
    ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
)


def _occurrence_item(*, row: ScheduledOccurrenceORM) -> ScheduledOccurrenceItem:
    """Map one durable occurrence row to its strict public projection.

    Args:
        row: Persisted ScheduledOccurrenceORM row.
    Return:
        ScheduledOccurrenceItem representation.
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
        result_summary=row.result_summary,
    )
    return result


async def load_pending_occurrences(
    *,
    session: AsyncSession,
    limit: int,
) -> PendingScheduleRunsResponse:
    """Return a bounded ordered page of admitted, unclaimed occurrences.

    Args:
        session: Open async console database session.
        limit: Maximum number of waiting occurrences to fetch.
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
        action = TypeAdapter(ScheduledAction).validate_json(row.action_json)
        pending.append(
            PendingScheduleRun(
                occurrence=_occurrence_item(row=row),
                action=action,
                workspace_id=row.workspace_id,
                workspace_name=row.workspace_name,
                prompt_text=row.prompt_text,
                skill_ids=list(row.skill_ids_json),
            )
        )
    result = PendingScheduleRunsResponse(runs=pending)
    return result


async def admit_due_schedule_occurrences(
    *,
    session: AsyncSession,
    now_ms: int,
    limit: int,
) -> int:
    """Atomically coalesce due schedules into at most one occurrence per observed tick.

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
        except HTTPException, ValidationError, ValueError, OSError:
            await _disable_invalid_schedule(
                session=session,
                schedule=schedule,
                due_at_ms=due_at_ms,
                now_ms=now_ms,
                detail="Stored schedule configuration failed validation",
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
        status_value = (
            ScheduleOccurrenceStatusEnum.SKIPPED.value
            if unresolved_id is not None
            else (
                ScheduleOccurrenceStatusEnum.BLOCKED.value
                if skill_error is not None
                else ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
            )
        )
        error = (
            "Previous occurrence is still unresolved" if unresolved_id is not None else skill_error
        )
        occurrence = ScheduledOccurrenceORM(
            occurrence_id=f"occ-{uuid4().hex}",
            schedule_id=schedule.schedule_id,
            trigger_key=f"due:{due_at_ms}",
            action_json=schedule.action_json,
            workspace_id=schedule.workspace_id,
            workspace_name=schedule.workspace_name,
            prompt_text=schedule.prompt_text,
            skill_ids_json=skill_ids,
            execution_kind=action.kind,
            status=status_value,
            due_at_ms=due_at_ms,
            created_at_ms=now_ms,
            updated_at_ms=now_ms,
            revision=1,
            executor_id=None,
            claim_token=None,
            dispatch_started_at_ms=None,
            execution_id=None,
            error=error,
            result_summary=None,
        )
        session.add(occurrence)
        await session.execute(
            update(ScheduleORM)
            .where(ScheduleORM.schedule_id == schedule.schedule_id)
            .values(
                last_run_at_ms=now_ms,
                last_run_status=status_value,
                updated_at_ms=now_ms,
            )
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
    Return:
        None.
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


async def create_manual_occurrence(
    *,
    session: AsyncSession,
    schedule_id: str,
    request_id: UUID,
    now_ms: int,
) -> ScheduledOccurrenceItem:
    """Atomically admit one explicit manual run with a stable request identity.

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
    unresolved_id = await session.scalar(
        select(ScheduledOccurrenceORM.occurrence_id)
        .where(
            ScheduledOccurrenceORM.schedule_id == schedule_id,
            ScheduledOccurrenceORM.status.in_(_MANUAL_UNRESOLVED_STATUSES),
        )
        .limit(1)
    )
    if unresolved_id is not None:
        raise console_conflict_error(message="A previous schedule occurrence is still unresolved")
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
    )
    session.add(occurrence)
    schedule.last_run_at_ms = now_ms
    schedule.last_run_status = ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
    schedule.updated_at_ms = now_ms
    await session.commit()
    result = _occurrence_item(row=occurrence)
    return result
