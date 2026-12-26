"""Bounded schedule and occurrence read projections."""

from __future__ import annotations

import logging

from pydantic import TypeAdapter
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.console.application.hub.console_scheduled_run_app import (
    _UNRESOLVED_STATUSES,
    _occurrence_item,
    _validation_reason,
)
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAction,
    ScheduledJobItem,
    ScheduleLivenessProjection,
    ScheduleTrigger,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleCreatorKindEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleOnParkedPolicyEnum,
)

_LOGGER = logging.getLogger(__name__)
# The columns `_occurrence_item` reads; the stored action, prompt and skills stay in the database.
_PROJECTED_OCCURRENCE_COLUMNS = (
    ScheduledOccurrenceORM.schedule_id,
    ScheduledOccurrenceORM.trigger_key,
    ScheduledOccurrenceORM.due_at_ms,
    ScheduledOccurrenceORM.created_at_ms,
    ScheduledOccurrenceORM.updated_at_ms,
    ScheduledOccurrenceORM.status,
    ScheduledOccurrenceORM.execution_kind,
    ScheduledOccurrenceORM.execution_id,
    ScheduledOccurrenceORM.error,
    ScheduledOccurrenceORM.result_summary,
)


def _schedule_item(
    *,
    schedule: ScheduleORM,
    latest: ScheduledOccurrenceORM | None,
    recent: list[ScheduledOccurrenceORM],
) -> ScheduledJobItem:
    """Project one stored schedule with its latest and recent occurrences.

    Args:
        schedule: Stored schedule row.
        latest: Latest active, unresolved or otherwise newest occurrence row.
        recent: Most recent occurrence rows, newest first.
    Return:
        Validated ScheduledJobItem; a corrupt stored row raises ValueError.
    """
    trigger: ScheduleTrigger | None = None
    action: ScheduledAction | None = None
    if schedule.trigger_json is not None and schedule.action_json is not None:
        trigger = TypeAdapter(ScheduleTrigger).validate_json(schedule.trigger_json)
        action = _action_from_json(action_json=schedule.action_json)
    has_intent = action is not None
    has_team = schedule.team_id is not None
    return ScheduledJobItem(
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
        team_name=schedule.team_name if has_team else None,
        organization_id=schedule.organization_id if has_team else None,
        organizer_profile_id=schedule.organizer_profile_id,
        organizer_name=schedule.organizer_name,
        organizer_role=schedule.organizer_role,
        created_by_kind=ScheduleCreatorKindEnum(schedule.created_by_kind),
        source_session_id=schedule.source_session_id,
        approval_state=ScheduleApprovalStateEnum(schedule.approval_state),
        escalation_reason=schedule.escalation_reason,
        inject_prior_summary=schedule.inject_prior_summary,
        trigger=trigger,
        action=action,
        next_run_at_ms=schedule.next_run_at_ms if has_intent else None,
        last_occurrence=_occurrence_item(row=latest) if latest is not None else None,
        recent_occurrences=[_occurrence_item(row=row) for row in recent],
        on_parked=ScheduleOnParkedPolicyEnum(schedule.on_parked),
        max_tick_duration_seconds=schedule.max_tick_duration_seconds,
        max_consecutive_failures=schedule.max_consecutive_failures,
        liveness=ScheduleLivenessProjection(
            consecutive_failures=schedule.consecutive_failures,
            consecutive_degraded_count=schedule.consecutive_degraded_count,
            max_consecutive_failures=schedule.max_consecutive_failures,
            circuit_open_at_ms=schedule.circuit_open_at_ms,
            last_healthy_at_ms=schedule.last_healthy_at_ms,
            deadman_alerted_at_ms=schedule.deadman_alerted_at_ms,
            forced_full_audit_every_k=schedule.forced_full_audit_every_k,
            tier0_tick_count=schedule.tier0_tick_count,
            tier0_scout_miss_count=schedule.tier0_scout_miss_count,
        ),
    )


async def load_schedules(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Load schedule list with typed trigger/action and its latest and recent occurrences.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ScheduledJobItem projections; invalid stored rows are logged and omitted.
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
                            (*_UNRESOLVED_STATUSES, ScheduleOccurrenceStatusEnum.PARKED.value)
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
            .options(load_only(*_PROJECTED_OCCURRENCE_COLUMNS, raiseload=True))
            .order_by(
                ScheduledOccurrenceORM.schedule_id.asc(),
                ranked_occurrences.c.recency_rank.asc(),
            )
            .execution_options(populate_existing=True)
        )
    ).all()
    latest_by_schedule: dict[str, ScheduledOccurrenceORM] = {}
    recent_by_schedule: dict[str, list[ScheduledOccurrenceORM]] = {}
    for occurrence, priority_rank, recency_rank in occurrence_rows:
        if int(priority_rank) == 1:
            latest_by_schedule.setdefault(occurrence.schedule_id, occurrence)
        if int(recency_rank) <= recent_limit:
            recent_by_schedule.setdefault(occurrence.schedule_id, []).append(occurrence)
    result: list[ScheduledJobItem] = []
    for schedule in schedules:
        try:
            item = _schedule_item(
                schedule=schedule,
                latest=latest_by_schedule.get(schedule.schedule_id),
                recent=recent_by_schedule.get(schedule.schedule_id, []),
            )
        except ValueError as error:
            _LOGGER.warning(
                "Omitting invalid schedule %s: %s",
                schedule.schedule_id,
                _validation_reason(error=error),
            )
            continue
        result.append(item)
    return result
