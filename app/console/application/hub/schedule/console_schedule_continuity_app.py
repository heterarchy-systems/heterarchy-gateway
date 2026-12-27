"""Schedule occurrence continuity, UUID parsing, chat thread scoping, and summary extraction."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select

from app.console.application.hub.console_schedule_receipt_app import report_schedule_occurrence
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.application.hub.schedule.liveness.console_schedule_tier0_triage_app import (
    is_forced_full_audit_prompt,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.discussion.console_discussion_schema import DiscussionSessionResponse
from app.console.schema.hub.console_schedule_schema import ReportScheduleOccurrenceRequest
from app.console.utils.result_summary_utils import cut_with_mark
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionTurnRoleEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import SettlementQualityEnum

_TERMINAL_REPORT_STATUSES: tuple[ScheduleReportStatusEnum, ...] = (
    ScheduleReportStatusEnum.COMPLETED,
    ScheduleReportStatusEnum.FAILED,
    ScheduleReportStatusEnum.PARKED,
)


class _TerminalConflictSnapshot(StrictSchemaModel):
    """Required-field snapshot verifying an idempotent terminal 409 conflict readback."""

    claim_token: str
    execution_id: str
    status: str
    error: str | None
    result_summary: str | None


def _matches_terminal_conflict_readback(
    *,
    current: ScheduledOccurrenceORM | None,
    claim_id: str,
    expected_execution_id: str | None,
    report_status: ScheduleReportStatusEnum,
    expected_error: str | None,
    expected_summary: str | None,
) -> bool:
    """Return True when a 409 conflict reflects the exact terminal transition already stored."""
    if current is None or current.claim_token is None or current.execution_id is None:
        return False
    if expected_execution_id is None or report_status not in _TERMINAL_REPORT_STATUSES:
        return False
    effective_summary = (
        expected_summary if report_status == ScheduleReportStatusEnum.COMPLETED else None
    )
    current_summary = (
        current.result_summary if report_status == ScheduleReportStatusEnum.COMPLETED else None
    )
    observed = _TerminalConflictSnapshot(
        claim_token=current.claim_token,
        execution_id=current.execution_id,
        status=current.status,
        error=current.error,
        result_summary=current_summary,
    )
    expected = _TerminalConflictSnapshot(
        claim_token=claim_id,
        execution_id=expected_execution_id,
        status=report_status.value,
        error=expected_error,
        result_summary=effective_summary,
    )
    return observed == expected


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduledRunContext:
    """Point-in-time schedule metadata and latest completed result summary for execution."""

    title: str
    team_id: str | None
    organization_id: str | None
    organizer_profile_id: str | None
    cron_expression: str
    prior_summary: str | None
    prior_completed_at_ms: int | None
    safe_mode_tick: bool
    forced_full_audit: bool
    max_tick_duration_seconds: int | None


def parse_canonical_non_nil_uuid(*, raw_value: str | None) -> UUID | None:
    """Parse a non-nil canonical UUID string, returning None for non-UUID or nil values.

    Args:
        raw_value: Optional raw UUID candidate string.
    Return:
        Canonical non-nil UUID instance or None.
    """
    if raw_value is None:
        return None
    cleaned = raw_value.strip().lower()
    if not cleaned:
        return None
    try:
        parsed = UUID(cleaned)
    except ValueError:
        return None
    if parsed.int == 0 or str(parsed) != cleaned:
        return None
    return parsed


def resolve_scheduled_chat_thread_id(
    *,
    base_thread_id: str,
    occurrence_id: str,
    team_id: str | None,
    cron_expression: str,
) -> str:
    """Derive a clean per-run chat thread ID for recurring or team-assigned chat schedules.

    Args:
        base_thread_id: Base thread identifier configured on ScheduledChatAction.
        occurrence_id: Current admitted occurrence identifier.
        team_id: Optional assigned Organization Team identifier.
        cron_expression: Schedule cron expression (empty for one-shot schedules).
    Return:
        Per-occurrence suffixed thread_id for recurring/team runs, or base_thread_id otherwise.
    """
    has_team = team_id is not None and bool(team_id.strip())
    is_recurring = bool(cron_expression.strip())
    if not has_team and not is_recurring:
        return base_thread_id
    suffix = occurrence_id[-8:]
    max_prefix = max(1, 160 - 1 - len(suffix))
    return f"{base_thread_id[:max_prefix]}-{suffix}"


async def load_prior_occurrence_context(
    *,
    database: ConsoleDatabase,
    schedule_id: str,
    current_occurrence_id: str,
) -> ScheduledRunContext:
    """Load schedule execution flags and the latest completed non-empty result_summary.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        schedule_id: Owning schedule identifier.
        current_occurrence_id: Currently executing occurrence identifier to exclude.
    Return:
        ScheduledRunContext snapshot for prompt injection and team resolution.
    """
    async with database.create_session() as session:
        schedule = await session.get(ScheduleORM, schedule_id)
        current_occ = await session.get(ScheduledOccurrenceORM, current_occurrence_id)
        title = schedule.title if schedule is not None else "Scheduled Run"
        team_id = schedule.team_id if schedule is not None else None
        organization_id = schedule.organization_id if schedule is not None else None
        organizer_profile_id = schedule.organizer_profile_id if schedule is not None else None
        cron_expression = schedule.cron_expression if schedule is not None else ""
        inject_prior = schedule.inject_prior_summary if schedule is not None else False
        safe_mode_tick = current_occ.safe_mode_tick if current_occ is not None else False
        forced_full_audit = (
            is_forced_full_audit_prompt(prompt_text=current_occ.prompt_text)
            if current_occ is not None
            else False
        )
        max_tick_duration_seconds = (
            schedule.max_tick_duration_seconds if schedule is not None else None
        )
        prior_summary: str | None = None
        prior_completed_at_ms: int | None = None
        if inject_prior:
            prior_rows = (
                await session.execute(
                    select(
                        ScheduledOccurrenceORM.result_summary,
                        ScheduledOccurrenceORM.updated_at_ms,
                    )
                    .where(
                        ScheduledOccurrenceORM.schedule_id == schedule_id,
                        ScheduledOccurrenceORM.occurrence_id != current_occurrence_id,
                        ScheduledOccurrenceORM.status
                        == ScheduleOccurrenceStatusEnum.COMPLETED.value,
                        ScheduledOccurrenceORM.result_summary.is_not(None),
                    )
                    .order_by(
                        ScheduledOccurrenceORM.updated_at_ms.desc(),
                        ScheduledOccurrenceORM.created_at_ms.desc(),
                        ScheduledOccurrenceORM.occurrence_id.asc(),
                    )
                    .limit(8)
                )
            ).all()
            for raw_summary, completed_ms in prior_rows:
                if raw_summary is not None and raw_summary.strip():
                    prior_summary = raw_summary.strip()
                    prior_completed_at_ms = completed_ms
                    break
    return ScheduledRunContext(
        title=title,
        team_id=team_id,
        organization_id=organization_id,
        organizer_profile_id=organizer_profile_id,
        cron_expression=cron_expression,
        prior_summary=prior_summary,
        prior_completed_at_ms=prior_completed_at_ms,
        safe_mode_tick=safe_mode_tick,
        forced_full_audit=forced_full_audit,
        max_tick_duration_seconds=max_tick_duration_seconds,
    )


def add_prior_summary(
    *,
    base_text: str,
    prior_summary: str | None,
    prior_completed_at_ms: int | None,
    objective_first: bool,
) -> str:
    """Join the current objective with the prior-run summary under its canonical Korean header.

    Args:
        base_text: Original scheduled message, discussion goal, or DAG prompt.
        prior_summary: Latest completed occurrence result_summary, if available.
        prior_completed_at_ms: Completion epoch milliseconds of the prior occurrence.
        objective_first: True for a discussion goal, whose first line titles the meeting.
    Return:
        Prompt text with the prior conclusion after or before the objective when non-empty.
    """
    if prior_summary is None or prior_completed_at_ms is None:
        return base_text
    cleaned_summary = prior_summary.strip()
    if not cleaned_summary:
        return base_text
    iso_utc = datetime.fromtimestamp(prior_completed_at_ms / 1000, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    summary_block = f"[직전 회차({iso_utc}) 결론 요약]\n{cleaned_summary}"
    if objective_first:
        return f"{base_text}\n\n{summary_block}"
    return f"{summary_block}\n\n[이번 회차 목표]\n{base_text}"


def bound_result_summary(*, text: str) -> str | None:
    """Keep a result within RESULT_SUMMARY_MAX_CHARS, ending a cut one with a line that says so.

    Args:
        text: Complete final text of a scheduled run.
    Return:
        Trimmed text, marked when it was cut, or None if empty.
    """
    cleaned = text.strip()
    bounded = cut_with_mark(
        text=cleaned,
        total_chars=len(cleaned),
        max_chars=int(ScheduleBudgetEnum.RESULT_SUMMARY_MAX_CHARS),
    )
    return bounded or None


def extract_discussion_result_summary(
    *,
    session_snapshot: DiscussionSessionResponse,
) -> str | None:
    """Extract the whole final Moderator synthesis turn text, or the completion headline.

    Args:
        session_snapshot: Completed DiscussionSessionResponse read from Orchestration.
    Return:
        Text bounded by ``bound_result_summary``, or None if empty.
    """
    completion = session_snapshot.latest_completion
    if completion is not None and completion.conclusion_turn_seq > 0:
        for turn in reversed(session_snapshot.turns):
            if turn.turn_seq == completion.conclusion_turn_seq and turn.text.strip():
                return bound_result_summary(text=turn.text)
    for turn in reversed(session_snapshot.turns):
        if (
            not turn.is_steering
            and str(turn.role) == DiscussionTurnRoleEnum.MODERATOR.value
            and turn.text.strip()
        ):
            return bound_result_summary(text=turn.text)
    if completion is not None and completion.summary_headline.strip():
        return bound_result_summary(text=completion.summary_headline)
    for turn in reversed(session_snapshot.turns):
        if turn.text.strip():
            return bound_result_summary(text=turn.text)
    return None


async def report_occurrence_transition(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    report_status: ScheduleReportStatusEnum,
    execution_id: str | None,
    error: str | None,
    result_summary: str | None,
    settlement_quality: SettlementQualityEnum | None,
) -> None:
    """Persist one occurrence receipt report inside a short DB transaction.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Orchestration caller for receipt verification.
        occurrence_id: Claimed occurrence identifier.
        claim_token: Active occurrence claim UUID string.
        report_status: Target ScheduleReportStatusEnum transition.
        execution_id: Optional upstream or chat receipt execution identifier.
        error: Optional failure or ambiguity explanation.
        result_summary: Optional bounded completion summary text.
        settlement_quality: Optional DAG settlement completeness classification.
    """
    claim_id = str(UUID(claim_token))
    payload = ReportScheduleOccurrenceRequest(
        claim_token=UUID(claim_id),
        status=report_status,
        execution_id=execution_id,
        error=error,
        result_summary=result_summary,
        settlement_quality=settlement_quality,
    )
    try:
        async with database.create_session() as session:
            await report_schedule_occurrence(
                session=session,
                occurrence_id=occurrence_id,
                payload=payload,
                now_ms=now_epoch_ms(),
                orchestration_calling=orchestration_calling,
            )
    except HTTPException as report_error:
        if report_error.status_code != status.HTTP_409_CONFLICT:
            raise
        expected_execution_id = execution_id.strip() if execution_id is not None else None
        expected_error = error.strip()[:1_000] if error is not None else None
        expected_summary = (
            result_summary.strip()
            if result_summary is not None and result_summary.strip()
            else None
        )
        async with database.create_session() as session:
            current = await session.get(
                ScheduledOccurrenceORM,
                occurrence_id,
                populate_existing=True,
            )
        if _matches_terminal_conflict_readback(
            current=current,
            claim_id=claim_id,
            expected_execution_id=expected_execution_id,
            report_status=report_status,
            expected_error=expected_error,
            expected_summary=expected_summary,
        ):
            return
        raise


async def validate_optional_workspace_path(*, workspace_path: str | None) -> None:
    """Reject missing or invalid explicit workspace directories before execution.

    Args:
        workspace_path: Optional absolute local directory path configured on the action.
    """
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


def merge_scheduled_skills(
    *, base_skills: list[str] | tuple[str, ...], extra_skills: list[str]
) -> list[str]:
    """Merge action-level and schedule-package skill IDs while preserving order.

    Args:
        base_skills: Skill identifiers attached directly on the scheduled action.
        extra_skills: Skill identifiers inherited from an attached Skill Package.
    Return:
        Deduplicated ordered list of non-blank skill identifiers.
    """
    return list(
        dict.fromkeys(skill.strip() for skill in [*base_skills, *extra_skills] if skill.strip())
    )
