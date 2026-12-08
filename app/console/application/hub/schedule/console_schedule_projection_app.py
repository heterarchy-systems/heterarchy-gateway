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
    ScheduledOccurrenceItem,
    ScheduleTrigger,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleCreatorKindEnum,
    ScheduleOccurrenceStatusEnum,
)


async def load_schedules_for_response(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Load schedule list with typed trigger/action and its latest and recent occurrences.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ScheduledJobItem projections.
    """
    schedules = list(
        await session.scalars(
            select(ScheduleORM)
            .order_by(
                ScheduleORM.created_at_ms.desc(),
                ScheduleORM.schedule_id.asc(),
            )
            .execution_options(populate_existing=True)
        )
    )
    recent_limit = int(ScheduleBudgetEnum.RECENT_OCCURRENCES_LIMIT)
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
        .label("priority_rank"),
        func.row_number()
        .over(
            partition_by=ScheduledOccurrenceORM.schedule_id,
            order_by=(
                ScheduledOccurrenceORM.created_at_ms.desc(),
                ScheduledOccurrenceORM.occurrence_id.asc(),
            ),
        )
        .label("recency_rank"),
    ).subquery()
    occurrence_rows = (
        await session.execute(
            select(
                ScheduledOccurrenceORM,
                ranked_occurrences.c.priority_rank,
                ranked_occurrences.c.recency_rank,
            )
            .join(
                ranked_occurrences,
                ScheduledOccurrenceORM.occurrence_id == ranked_occurrences.c.occurrence_id,
            )
            .where(
                (ranked_occurrences.c.priority_rank == 1)
                | (ranked_occurrences.c.recency_rank <= recent_limit)
            )
            .order_by(
                ScheduledOccurrenceORM.schedule_id.asc(),
                ranked_occurrences.c.recency_rank.asc(),
            )
            .execution_options(populate_existing=True)
        )
    ).all()
    latest_by_schedule: dict[str, ScheduledOccurrenceORM] = {}
    recent_by_schedule: dict[str, list[ScheduledOccurrenceItem]] = {}
    for occurrence, priority_rank, recency_rank in occurrence_rows:
        if int(priority_rank) == 1:
            latest_by_schedule.setdefault(occurrence.schedule_id, occurrence)
        if int(recency_rank) <= recent_limit:
            recent_by_schedule.setdefault(occurrence.schedule_id, []).append(
                _occurrence_item(row=occurrence)
            )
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
                updated_at_ms=schedule.updated_at_ms,
                team_id=schedule.team_id,
                team_name=schedule.team_name,
                organization_id=schedule.organization_id,
                created_by_kind=ScheduleCreatorKindEnum(schedule.created_by_kind),
                source_session_id=schedule.source_session_id,
                approval_state=ScheduleApprovalStateEnum(schedule.approval_state),
                escalation_reason=schedule.escalation_reason,
                inject_prior_summary=schedule.inject_prior_summary,
                trigger=trigger,
                action=action,
                next_run_at_ms=next_run_at_ms,
                last_occurrence=_occurrence_item(row=latest) if latest is not None else None,
                recent_occurrences=recent_by_schedule.get(schedule.schedule_id, []),
            )
        )
    return result
