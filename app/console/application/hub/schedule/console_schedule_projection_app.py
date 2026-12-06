"""Bounded schedule and occurrence read projections."""

from __future__ import annotations

from pydantic import TypeAdapter
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_scheduled_run_app import _occurrence_item
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledJobItem,
    ScheduleTrigger,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleOccurrenceStatusEnum


async def load_schedules_for_response(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Load schedule list with typed trigger/action and its latest durable occurrence.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ScheduledJobItem projections.
    """
    schedules = list(
        await session.scalars(
            select(ScheduleORM).order_by(
                ScheduleORM.created_at_ms.desc(),
                ScheduleORM.schedule_id.asc(),
            )
        )
    )
    ranked_occurrences = select(
        ScheduledOccurrenceORM.occurrence_id.label("occurrence_id"),
        func.row_number()
        .over(
            partition_by=ScheduledOccurrenceORM.schedule_id,
            order_by=(
                case(
                    (
                        ScheduledOccurrenceORM.status.in_(
                            (
                                ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
                                ScheduleOccurrenceStatusEnum.DISPATCHING.value,
                                ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
                                ScheduleOccurrenceStatusEnum.RUNNING.value,
                                ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                            )
                        ),
                        0,
                    ),
                    else_=1,
                ).asc(),
                ScheduledOccurrenceORM.created_at_ms.desc(),
                ScheduledOccurrenceORM.occurrence_id.asc(),
            ),
        )
        .label("rank"),
    ).subquery()
    latest_occurrence_ids = select(ranked_occurrences.c.occurrence_id).where(
        ranked_occurrences.c.rank == 1
    )
    latest_rows = list(
        await session.scalars(
            select(ScheduledOccurrenceORM).where(
                ScheduledOccurrenceORM.occurrence_id.in_(latest_occurrence_ids)
            )
        )
    )
    latest_by_schedule: dict[str, ScheduledOccurrenceORM] = {}
    for occurrence in latest_rows:
        latest_by_schedule.setdefault(occurrence.schedule_id, occurrence)
    result: list[ScheduledJobItem] = []
    for schedule in schedules:
        has_intent = schedule.trigger_json is not None and schedule.action_json is not None
        if not has_intent:
            trigger = None
            action = None
            next_run_at_ms = None
        else:
            trigger = TypeAdapter(ScheduleTrigger).validate_json(schedule.trigger_json or "")
            action = _action_from_json(action_json=schedule.action_json or "")
            next_run_at_ms = schedule.next_run_at_ms
        latest = latest_by_schedule.get(schedule.schedule_id)
        result.append(
            ScheduledJobItem(
                schedule_id=schedule.schedule_id,
                title=schedule.title,
                workspace_id=schedule.workspace_id,
                workspace_name=schedule.workspace_name,
                prompt_text=schedule.prompt_text,
                cron_expression=schedule.cron_expression,
                frequency_label=schedule.frequency_label,
                skill_package_id=schedule.skill_package_id,
                enabled=schedule.enabled and has_intent,
                last_run_at_ms=schedule.last_run_at_ms if has_intent else None,
                last_run_status=(
                    schedule.last_run_status
                    if has_intent
                    else ("legacy_unverified" if schedule.last_run_status is not None else None)
                ),
                created_at_ms=schedule.created_at_ms,
                trigger=trigger,
                action=action,
                next_run_at_ms=next_run_at_ms,
                last_occurrence=_occurrence_item(row=latest) if latest is not None else None,
            )
        )
    return result
