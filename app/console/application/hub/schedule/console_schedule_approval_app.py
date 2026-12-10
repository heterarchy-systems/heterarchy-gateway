"""Differential autonomy gate, schedule update, CEO approval, and occurrence resolution."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import TypeAdapter
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.schedule.console_schedule_intent_app import (
    _prompt_text,
    _trigger_values,
    _validate_action_workspace,
    prepare_schedule_intent,
    require_schedule_organization_in_project,
    resolve_schedule_team_target,
)
from app.console.application.hub.schedule.console_schedule_projection_app import (
    load_schedules_for_response,
)
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_not_found_error,
)
from app.console.schema.hub.console_schedule_schema import (
    DecideScheduleApprovalRequest,
    ResolveScheduleOccurrenceRequest,
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    SchedulesResponse,
    ScheduleTrigger,
    UpdateScheduleRequest,
)
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalDecisionEnum,
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleComposerApprovalModeEnum,
    ScheduleCreatorKindEnum,
    ScheduleOccurrenceResolutionEnum,
    ScheduleOccurrenceStatusEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleApprovalOutcome:
    """Computed approval gate state, enabled flag, and diagnostic escalation reason."""

    approval_state: ScheduleApprovalStateEnum
    enabled: bool
    escalation_reason: str | None


def _clean_optional_text(*, value: str | None, max_chars: int) -> str | None:
    """Trim an optional string and return None when empty or omitted.

    Args:
        value: Optional raw text input.
        max_chars: Maximum character length to retain.
    Return:
        Trimmed bounded text or None.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_chars]


def _requests_full_host_access(*, action: ScheduledAction) -> bool:
    """Report whether a scheduled action requests unrestricted host access.

    Args:
        action: Validated ScheduledAction variant.
    Return:
        True when chat or DAG requests full host access.
    """
    if isinstance(action, ScheduledChatAction):
        return action.request.approval_mode == ConsoleChatApprovalModeEnum.FULL_ACCESS
    if isinstance(action, ScheduledDagAction):
        return action.request.approval_mode == ScheduleComposerApprovalModeEnum.FULL_ACCESS
    return False


def _is_sub_hourly_write_dag(
    *,
    trigger: ScheduleTrigger,
    action: ScheduledAction,
    now_ms: int,
) -> bool:
    """Report whether a recurring cron DAG requests workspace writes more often than 60 minutes.

    Args:
        trigger: Validated one-shot or cron ScheduleTrigger.
        action: Validated ScheduledAction variant.
        now_ms: Current Unix epoch milliseconds for consecutive cron interval evaluation.
    Return:
        True when a write-enabled DAG cron fires with interval < 3,600,000 ms.
    """
    if trigger.kind != "cron" or not isinstance(action, ScheduledDagAction):
        return False
    write_modes = {
        ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME,
        ScheduleComposerApprovalModeEnum.FULL_ACCESS,
    }
    if action.request.approval_mode not in write_modes:
        return False
    next1 = next_cron_run_at_ms(
        expression=trigger.cron_expression,
        timezone=trigger.timezone,
        after_ms=now_ms,
    )
    next2 = next_cron_run_at_ms(
        expression=trigger.cron_expression,
        timezone=trigger.timezone,
        after_ms=next1,
    )
    min_interval_ms = int(ScheduleBudgetEnum.MIN_AUTONOMOUS_WRITE_CRON_INTERVAL_MS)
    return (next2 - next1) < min_interval_ms


def _evaluate_approval_policy(
    *,
    created_by_kind: ScheduleCreatorKindEnum,
    trigger: ScheduleTrigger,
    action: ScheduledAction,
    requires_ceo_approval: bool,
    escalation_reason: str | None,
    now_ms: int,
) -> ScheduleApprovalOutcome:
    """Apply differential autonomy rules for user, agent_mcp, and discussion_handoff schedules.

    Args:
        created_by_kind: Creator origin category.
        trigger: Validated ScheduleTrigger configuration.
        action: Validated ScheduledAction configuration.
        requires_ceo_approval: Explicit CEO escalation flag from caller/moderator.
        escalation_reason: Optional caller-provided escalation reason.
        now_ms: Current Unix epoch milliseconds.
    Return:
        ScheduleApprovalOutcome determining initial approval_state and enabled status.
    """
    cleaned_reason = _clean_optional_text(value=escalation_reason, max_chars=500)
    if created_by_kind == ScheduleCreatorKindEnum.USER:
        if requires_ceo_approval:
            return ScheduleApprovalOutcome(
                approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL,
                enabled=False,
                escalation_reason=cleaned_reason or "CEO 결재가 명시적으로 요청된 스케줄입니다.",
            )
        return ScheduleApprovalOutcome(
            approval_state=ScheduleApprovalStateEnum.APPROVED,
            enabled=True,
            escalation_reason=cleaned_reason,
        )

    if _requests_full_host_access(action=action):
        return ScheduleApprovalOutcome(
            approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL,
            enabled=False,
            escalation_reason=(
                cleaned_reason
                or "전체 호스트 접근 권한(full-access)이 요청되어 CEO 사전 결재가 필요합니다."
            ),
        )
    if _is_sub_hourly_write_dag(trigger=trigger, action=action, now_ms=now_ms):
        return ScheduleApprovalOutcome(
            approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL,
            enabled=False,
            escalation_reason=(
                cleaned_reason
                or "60분 미만 주기의 워크스페이스 쓰기(DAG) 스케줄은 CEO 사전 결재가 필요합니다."
            ),
        )
    if requires_ceo_approval:
        return ScheduleApprovalOutcome(
            approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL,
            enabled=False,
            escalation_reason=(
                cleaned_reason
                or "자율 에이전트 또는 모더레이터가 중요 의사결정 사안으로 CEO 결재를 요청했습니다."
            ),
        )
    return ScheduleApprovalOutcome(
        approval_state=ScheduleApprovalStateEnum.APPROVED,
        enabled=True,
        escalation_reason=cleaned_reason,
    )


class ScheduleApprovalPolicy:
    """Evaluate differential autonomy vs CEO escalation gates for schedule mutations."""

    @staticmethod
    def evaluate(
        *,
        created_by_kind: ScheduleCreatorKindEnum,
        trigger: ScheduleTrigger,
        action: ScheduledAction,
        requires_ceo_approval: bool,
        escalation_reason: str | None,
        now_ms: int,
    ) -> ScheduleApprovalOutcome:
        """Compute approval state, enabled flag, and Korean escalation reason.

        Args:
            created_by_kind: Origin category of the schedule creator.
            trigger: Validated one-shot or cron ScheduleTrigger.
            action: Validated chat, discussion, or DAG ScheduledAction.
            requires_ceo_approval: Explicit escalation flag.
            escalation_reason: Optional caller-supplied reason string.
            now_ms: Current Unix epoch milliseconds.
        Return:
            ScheduleApprovalOutcome for persistence on ScheduleORM.
        """
        result = _evaluate_approval_policy(
            created_by_kind=created_by_kind,
            trigger=trigger,
            action=action,
            requires_ceo_approval=requires_ceo_approval,
            escalation_reason=escalation_reason,
            now_ms=now_ms,
        )
        return result


def _approved_next_run_at_ms(*, trigger: ScheduleTrigger, now_ms: int) -> int:
    """Compute next_run_at_ms when approving a pending or edited schedule.

    Args:
        trigger: Validated ScheduleTrigger loaded from trigger_json.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Future UTC epoch milliseconds for next due admission.
    """
    if trigger.kind == "cron":
        return next_cron_run_at_ms(
            expression=trigger.cron_expression,
            timezone=trigger.timezone,
            after_ms=now_ms,
        )
    if trigger.run_at_ms <= now_ms:
        return now_ms + int(ScheduleBudgetEnum.APPROVED_OVERDUE_ONCE_DELAY_MS)
    return trigger.run_at_ms


async def update_schedule_entry(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    schedule_id: str,
    payload: UpdateScheduleRequest,
) -> SchedulesResponse:
    """Update an existing schedule via operator REST UI and recompute due admission state.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller for the Organization check.
        schedule_id: Target schedule identifier.
        payload: Validated UpdateScheduleRequest payload.
    Return:
        SchedulesResponse containing refreshed schedules.
    """
    row = await session.get(ScheduleORM, schedule_id)
    if row is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    now_ms = now_epoch_ms()
    _validate_action_workspace(action=payload.action, workspace_id=payload.workspace_id)
    team_target = resolve_schedule_team_target(
        team_id=payload.team_id, organization_id=payload.organization_id
    )
    await require_schedule_organization_in_project(
        orchestration_calling=orchestration_calling,
        workspace_id=payload.workspace_id,
        organization_id=team_target.organization_id,
    )
    _, cron_expression, _, _, default_label = _trigger_values(trigger=payload.trigger)
    prepared = await prepare_schedule_intent(
        session=session,
        trigger=payload.trigger,
        action=payload.action,
        skill_package_id=payload.skill_package_id,
        now_ms=now_ms,
        allow_past_once=not payload.enabled,
    )
    frequency_label = (
        _clean_optional_text(value=payload.frequency_label, max_chars=128) or default_label
    )
    approval_state = (
        ScheduleApprovalStateEnum.APPROVED.value if payload.enabled else row.approval_state
    )
    effective_enabled = (
        payload.enabled and approval_state == ScheduleApprovalStateEnum.APPROVED.value
    )
    next_run_at_ms = prepared.next_run_at_ms if effective_enabled else None
    await session.execute(
        update(ScheduleORM)
        .where(ScheduleORM.schedule_id == schedule_id)
        .values(
            title=payload.title.strip(),
            workspace_id=payload.workspace_id.strip() if payload.workspace_id else None,
            workspace_name=payload.workspace_name.strip(),
            prompt_text=_prompt_text(action=payload.action).strip(),
            cron_expression=cron_expression,
            frequency_label=frequency_label,
            skill_package_id=payload.skill_package_id,
            team_id=team_target.team_id,
            team_name=_clean_optional_text(value=payload.team_name, max_chars=255),
            organization_id=team_target.organization_id,
            inject_prior_summary=payload.inject_prior_summary,
            approval_state=approval_state,
            enabled=effective_enabled,
            trigger_json=prepared.trigger_json,
            action_json=prepared.action_json,
            skill_ids_json=list(prepared.skill_ids_json),
            package_skill_ids_json=list(prepared.package_skill_ids_json),
            next_run_at_ms=next_run_at_ms,
            updated_at_ms=now_ms,
            admission_revision=ScheduleORM.admission_revision + 1,
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    schedules = await load_schedules_for_response(session=session)
    return SchedulesResponse(schedules=schedules)


async def decide_schedule_approval_entry(
    *,
    session: AsyncSession,
    schedule_id: str,
    payload: DecideScheduleApprovalRequest,
) -> SchedulesResponse:
    """Apply CEO approve or reject decision on a schedule entry.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
        payload: Validated CEO approval decision payload.
    Return:
        SchedulesResponse containing refreshed schedules.
    """
    row = await session.get(ScheduleORM, schedule_id)
    if row is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    if row.trigger_json is None or row.action_json is None:
        raise console_conflict_error(
            message="Legacy schedule intent is inactive and must be recreated"
        )
    now_ms = now_epoch_ms()
    if payload.decision == ScheduleApprovalDecisionEnum.APPROVE:
        trigger = TypeAdapter(ScheduleTrigger).validate_json(row.trigger_json)
        next_run_at_ms: int | None = _approved_next_run_at_ms(trigger=trigger, now_ms=now_ms)
        target_state = ScheduleApprovalStateEnum.APPROVED.value
        enabled = True
    else:
        next_run_at_ms = None
        target_state = ScheduleApprovalStateEnum.REJECTED.value
        enabled = False
    await session.execute(
        update(ScheduleORM)
        .where(ScheduleORM.schedule_id == schedule_id)
        .values(
            approval_state=target_state,
            enabled=enabled,
            next_run_at_ms=next_run_at_ms,
            updated_at_ms=now_ms,
            admission_revision=ScheduleORM.admission_revision + 1,
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    schedules = await load_schedules_for_response(session=session)
    return SchedulesResponse(schedules=schedules)


async def resolve_schedule_occurrence_entry(
    *,
    session: AsyncSession,
    occurrence_id: str,
    payload: ResolveScheduleOccurrenceRequest,
) -> SchedulesResponse:
    """Resolve an occurrence in dispatch_unknown to failed or completed under operator review.

    Args:
        session: Open async console database session.
        occurrence_id: Target occurrence identifier.
        payload: Validated operator resolution request.
    Return:
        SchedulesResponse containing refreshed schedules.
    """
    row = await session.get(ScheduledOccurrenceORM, occurrence_id)
    if row is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{occurrence_id}' was not found"
        )
    if row.status != ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value:
        raise console_conflict_error(
            message="Only occurrences in dispatch_unknown state can be manually resolved"
        )
    now_ms = now_epoch_ms()
    cleaned_note = _clean_optional_text(value=payload.note, max_chars=500)
    if payload.resolution == ScheduleOccurrenceResolutionEnum.MARK_COMPLETED:
        target_status = ScheduleOccurrenceStatusEnum.COMPLETED.value
        resolved_error: str | None = None
        resolved_summary = row.result_summary or cleaned_note
    else:
        target_status = ScheduleOccurrenceStatusEnum.FAILED.value
        resolved_error = cleaned_note or row.error
        resolved_summary = row.result_summary
    changed_id = await session.scalar(
        update(ScheduledOccurrenceORM)
        .where(
            ScheduledOccurrenceORM.occurrence_id == occurrence_id,
            ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
            ScheduledOccurrenceORM.revision == row.revision,
        )
        .values(
            status=target_status,
            error=resolved_error,
            result_summary=resolved_summary,
            updated_at_ms=now_ms,
            revision=ScheduledOccurrenceORM.revision + 1,
        )
        .returning(ScheduledOccurrenceORM.occurrence_id)
        .execution_options(synchronize_session=False)
    )
    if changed_id is None:
        raise console_conflict_error(
            message="Schedule occurrence state changed concurrently; reload and retry"
        )
    await session.execute(
        update(ScheduleORM)
        .where(ScheduleORM.schedule_id == row.schedule_id)
        .values(
            last_run_status=target_status,
            updated_at_ms=now_ms,
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    schedules = await load_schedules_for_response(session=session)
    return SchedulesResponse(schedules=schedules)
