"""Streamable HTTP MCP schedule update tool with CEO approval-gate re-enforcement."""

from __future__ import annotations

import json
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_schedule_app import load_schedules
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.hub.console_scheduled_run_app import (
    clear_prelaunch_unresolved_occurrences,
)
from app.console.application.hub.schedule.console_schedule_approval_app import (
    ScheduleApprovalPolicy,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _prompt_text,
    _trigger_values,
    _validate_action_workspace,
    prepare_schedule_intent,
    require_schedule_organization_in_project,
    resolve_schedule_team_target,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    validate_max_tick_duration,
)
from app.console.application.hub.schedule.organizer.console_schedule_organizer_app import (
    ResolvedScheduleOrganizer,
    bind_organizer_model_onto_action,
    resolve_organization_schedule_organizer,
    resolve_standalone_schedule_organizer,
)
from app.console.application.oauth_mcp.console_mcp_schedule_helpers_app import (
    optional_mcp_bool,
    patch_action_for_mcp_update,
    synthesize_mcp_trigger,
)
from app.console.application.runtime.console_runtime_settings_app import load_cli_enabled_map
from app.console.database.console_hub_orm import ScheduleORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.hub.console_schedule_schema import ScheduledAction, ScheduleTrigger
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.json_field_utils import optional_non_empty_str, optional_strict_int
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleCreatorKindEnum,
    ScheduleOnParkedPolicyEnum,
)


def parse_mcp_on_parked_policy(
    *,
    raw_value: str | None,
    default: ScheduleOnParkedPolicyEnum,
) -> ScheduleOnParkedPolicyEnum:
    """Validate an optional ``on_parked`` MCP argument or return ``default``.

    Args:
        raw_value: Optional raw ``on_parked`` string from MCP arguments.
        default: Policy used when ``raw_value`` is None.
    Return:
        Validated ScheduleOnParkedPolicyEnum member.
    """
    if raw_value is None:
        return default
    try:
        return ScheduleOnParkedPolicyEnum(raw_value)
    except ValueError as err:
        raise console_invalid_error(
            message="on_parked must be 'skip', 'continue', or 'safe_mode_tick'"
        ) from err


async def update_schedule_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    schedule_runner: ConsoleScheduleRunner,
) -> str:
    """Update an existing schedule via MCP while re-enforcing ScheduleApprovalPolicy.

    Args:
        arguments: Parsed MCP tool arguments for heterarchy_update_schedule.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller for Organization validation.
        schedule_runner: Daemon runner woken when the updated schedule remains enabled.
    Return:
        Formatted JSON representation of the updated ScheduledJobItem.
    """
    schedule_id = optional_non_empty_str(value=arguments.get("schedule_id"))
    if schedule_id is None:
        raise console_invalid_error(message="schedule_id is required")
    row = await session.get(ScheduleORM, schedule_id)
    if row is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    if row.trigger_json is None or row.action_json is None:
        raise console_conflict_error(
            message="Legacy schedule intent is inactive and must be recreated"
        )

    now_ms = now_epoch_ms()
    existing_trigger = TypeAdapter(ScheduleTrigger).validate_json(row.trigger_json)
    existing_action = TypeAdapter(ScheduledAction).validate_json(row.action_json)
    new_trigger = synthesize_mcp_trigger(
        arguments=arguments,
        existing_trigger=existing_trigger,
        now_ms=now_ms,
    )
    new_action = patch_action_for_mcp_update(existing_action=existing_action, arguments=arguments)
    _validate_action_workspace(action=new_action, workspace_id=row.workspace_id)
    _, cron_expression, _, _, default_label = _trigger_values(trigger=new_trigger)
    effective_on_parked = parse_mcp_on_parked_policy(
        raw_value=optional_non_empty_str(value=arguments.get("on_parked")),
        default=ScheduleOnParkedPolicyEnum(row.on_parked),
    ).value
    max_tick_arg = optional_strict_int(value=arguments.get("max_tick_duration_seconds"))
    effective_max_tick = max_tick_arg if max_tick_arg is not None else row.max_tick_duration_seconds
    validate_max_tick_duration(
        trigger=new_trigger,
        max_tick_duration_seconds=effective_max_tick,
    )
    max_failures_arg = optional_strict_int(value=arguments.get("max_consecutive_failures"))
    effective_max_failures = (
        max_failures_arg if max_failures_arg is not None else row.max_consecutive_failures
    )
    if effective_max_failures < 0 or effective_max_failures > 100:
        raise console_invalid_error(message="max_consecutive_failures must be between 0 and 100")
    forced_audit_arg = optional_strict_int(value=arguments.get("forced_full_audit_every_k"))
    effective_forced_every_k = (
        forced_audit_arg if forced_audit_arg is not None else row.forced_full_audit_every_k
    )
    if effective_forced_every_k is not None and (
        effective_forced_every_k < 1 or effective_forced_every_k > 1000
    ):
        raise console_invalid_error(message="forced_full_audit_every_k must be between 1 and 1000")
    requested_enabled = optional_mcp_bool(arguments=arguments, key="enabled", default=row.enabled)
    prepared = await prepare_schedule_intent(
        session=session,
        trigger=new_trigger,
        action=new_action,
        skill_package_id=row.skill_package_id,
        now_ms=now_ms,
        allow_past_once=not requested_enabled,
    )

    requires_ceo = optional_mcp_bool(
        arguments=arguments,
        key="requires_ceo_approval",
        default=False,
    )
    raw_reason = (
        optional_non_empty_str(value=arguments.get("escalation_reason"))
        if "escalation_reason" in arguments
        else row.escalation_reason
    )
    policy = ScheduleApprovalPolicy.evaluate(
        created_by_kind=ScheduleCreatorKindEnum.AGENT_MCP,
        trigger=new_trigger,
        action=new_action,
        requires_ceo_approval=requires_ceo,
        escalation_reason=raw_reason,
        now_ms=now_ms,
    )
    was_unapproved = row.approval_state != ScheduleApprovalStateEnum.APPROVED.value
    if was_unapproved or policy.approval_state != ScheduleApprovalStateEnum.APPROVED:
        approval_state = ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value
        effective_enabled = False
        next_run_at_ms: int | None = None
        escalation_reason = (
            policy.escalation_reason
            or row.escalation_reason
            or "CEO 결재 대기/반려 상태인 스케줄은 에이전트 업데이트로 자동 승인되지 않습니다."
        )
    else:
        approval_state = ScheduleApprovalStateEnum.APPROVED.value
        effective_enabled = requested_enabled
        next_run_at_ms = prepared.next_run_at_ms if effective_enabled else None
        escalation_reason = policy.escalation_reason

    new_title = optional_non_empty_str(value=arguments.get("title")) or row.title
    new_label = optional_non_empty_str(value=arguments.get("frequency_label")) or default_label
    team_target = resolve_schedule_team_target(
        team_id=(
            optional_non_empty_str(value=arguments.get("team_id"))
            if "team_id" in arguments
            else row.team_id
        ),
        organization_id=(
            optional_non_empty_str(value=arguments.get("organization_id"))
            if "organization_id" in arguments
            else row.organization_id
        ),
    )
    await require_schedule_organization_in_project(
        orchestration_calling=orchestration_calling,
        workspace_id=row.workspace_id,
        organization_id=team_target.organization_id,
    )
    enabled_map = await load_cli_enabled_map(session=session)
    requested_org_pid = (
        optional_non_empty_str(value=arguments.get("organizer_profile_id"))
        if "organizer_profile_id" in arguments
        else (
            row.organizer_profile_id if team_target.organization_id == row.organization_id else None
        )
    )
    updated_organizer: ResolvedScheduleOrganizer | None = None
    if requested_org_pid is not None:
        if team_target.organization_id is not None and team_target.team_id is not None:
            updated_organizer = await resolve_organization_schedule_organizer(
                calling=orchestration_calling,
                organization_id=UUID(team_target.organization_id),
                team_id=UUID(team_target.team_id),
                requested_organizer_profile_id=requested_org_pid,
                enabled_map=enabled_map,
                for_preflight=False,
            )
        else:
            _, updated_organizer = await resolve_standalone_schedule_organizer(
                calling=orchestration_calling,
                requested_organizer_profile_id=requested_org_pid,
                explicit_provider=None,
                explicit_model_id=None,
                explicit_effect=None,
                enabled_map=enabled_map,
            )
        if updated_organizer is not None:
            new_action = bind_organizer_model_onto_action(
                action=new_action,
                organizer=updated_organizer,
            )
            prepared = await prepare_schedule_intent(
                session=session,
                trigger=new_trigger,
                action=new_action,
                skill_package_id=row.skill_package_id,
                now_ms=now_ms,
                allow_past_once=not requested_enabled,
            )
    new_team_name = (
        optional_non_empty_str(value=arguments.get("team_name"))
        if "team_name" in arguments
        else row.team_name
    )
    new_inject = optional_mcp_bool(
        arguments=arguments,
        key="inject_prior_summary",
        default=row.inject_prior_summary,
    )

    if effective_enabled:
        await clear_prelaunch_unresolved_occurrences(
            session=session,
            schedule_id=schedule_id,
            now_ms=now_ms,
        )
    await session.execute(
        update(ScheduleORM)
        .where(ScheduleORM.schedule_id == schedule_id)
        .values(
            title=new_title,
            prompt_text=_prompt_text(action=new_action).strip(),
            cron_expression=cron_expression,
            frequency_label=new_label,
            team_id=team_target.team_id,
            team_name=new_team_name,
            organization_id=team_target.organization_id,
            organizer_profile_id=(
                str(updated_organizer.profile_id) if updated_organizer is not None else None
            ),
            organizer_name=(
                updated_organizer.display_name if updated_organizer is not None else None
            ),
            organizer_role=updated_organizer.role if updated_organizer is not None else None,
            inject_prior_summary=new_inject,
            approval_state=approval_state,
            escalation_reason=escalation_reason,
            enabled=effective_enabled,
            trigger_json=prepared.trigger_json,
            action_json=prepared.action_json,
            skill_ids_json=list(prepared.skill_ids_json),
            package_skill_ids_json=list(prepared.package_skill_ids_json),
            next_run_at_ms=next_run_at_ms,
            updated_at_ms=now_ms,
            admission_revision=ScheduleORM.admission_revision + 1,
            on_parked=effective_on_parked,
            max_tick_duration_seconds=effective_max_tick,
            max_consecutive_failures=effective_max_failures,
            forced_full_audit_every_k=effective_forced_every_k,
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    if effective_enabled:
        schedule_runner.wake()
    schedules = await load_schedules(session=session)
    updated_item = next(item for item in schedules if item.schedule_id == schedule_id)
    return json.dumps(
        updated_item.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        indent=2,
    )
