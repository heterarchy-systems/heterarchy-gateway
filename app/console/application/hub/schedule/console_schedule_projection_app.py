"""Bounded schedule and occurrence read projections."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import TypeAdapter
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_scheduled_run_app import (
    _UNRESOLVED_STATUSES,
    _occurrence_item,
)
from app.console.application.hub.schedule.console_schedule_source_app import _action_from_json
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledJobItem,
    ScheduledOccurrenceItem,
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


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduledTeamBindingDto:
    """Grouped Organization Team binding requiring a non-null team_id when present."""

    team_id: str
    team_name: str | None
    organization_id: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleOrganizerSummaryDto:
    """Grouped schedule organizer metadata keyed by non-null organizer profile UUID."""

    profile_id: str
    name: str | None
    role: str | None


def _build_team_binding(*, schedule: ScheduleORM) -> ScheduledTeamBindingDto | None:
    """Assemble an optional grouped Team binding from persisted schedule columns.

    Args:
        schedule: Persisted ScheduleORM row.
    Return:
        ScheduledTeamBindingDto when team_id is set, else None.
    """
    if schedule.team_id is None:
        return None
    result = ScheduledTeamBindingDto(
        team_id=schedule.team_id,
        team_name=schedule.team_name,
        organization_id=schedule.organization_id,
    )
    return result


def _build_organizer_summary(*, schedule: ScheduleORM) -> ScheduleOrganizerSummaryDto | None:
    """Assemble an optional grouped organizer summary from persisted schedule columns.

    Args:
        schedule: Persisted ScheduleORM row.
    Return:
        ScheduleOrganizerSummaryDto when organizer_profile_id is set, else None.
    """
    if schedule.organizer_profile_id is None:
        return None
    result = ScheduleOrganizerSummaryDto(
        profile_id=schedule.organizer_profile_id,
        name=schedule.organizer_name,
        role=schedule.organizer_role,
    )
    return result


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
        team_binding = _build_team_binding(schedule=schedule)
        organizer = _build_organizer_summary(schedule=schedule)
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
                team_id=team_binding.team_id if team_binding is not None else None,
                team_name=team_binding.team_name if team_binding is not None else None,
                organization_id=(
                    team_binding.organization_id if team_binding is not None else None
                ),
                organizer_profile_id=organizer.profile_id if organizer is not None else None,
                organizer_name=(
                    organizer.name if organizer is not None else schedule.organizer_name
                ),
                organizer_role=(
                    organizer.role if organizer is not None else schedule.organizer_role
                ),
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
        )
    return result
