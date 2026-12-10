"""Streamable HTTP MCP schedule listing, creation, update, deletion, and run-now tools."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_schedule_app import (
    create_schedule_entry,
    delete_schedule_entry,
    load_schedules,
    read_schedule_items,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.hub.console_scheduled_run_app import create_manual_occurrence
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
from app.console.application.oauth_mcp.console_mcp_schedule_helpers_app import (
    optional_mcp_bool,
    patch_action_for_mcp_update,
    resolve_dag_forge_scope,
    resolve_default_active_models,
    resolve_mcp_project_binding,
    synthesize_mcp_trigger,
)
from app.console.application.oauth_mcp.console_mcp_schedule_schemas_app import (
    create_schedule_input_schema,
    list_schedules_input_schema,
    schedule_id_only_input_schema,
    update_schedule_input_schema,
)
from app.console.database.console_hub_orm import ScheduleORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_schema import (
    CreateDiscussionRequest,
    DiscussionModelsInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.console.schema.hub.console_schedule_schema import (
    CreateScheduleRequest,
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDagRequest,
    ScheduledDiscussionAction,
    ScheduledJobItem,
    ScheduleTrigger,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.json_field_utils import optional_non_empty_str, optional_strict_int
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionSeatProviderEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleComposerApprovalModeEnum,
    ScheduleCreatorKindEnum,
)

__all__ = [
    "create_schedule_input_schema",
    "create_schedule_mcp_tool",
    "delete_schedule_mcp_tool",
    "list_schedules_input_schema",
    "list_schedules_mcp_tool",
    "run_schedule_now_mcp_tool",
    "schedule_id_only_input_schema",
    "update_schedule_input_schema",
    "update_schedule_mcp_tool",
]


async def list_schedules_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
) -> str:
    """List schedules with optional workspace, team, organization, and approval_state filters.

    Args:
        arguments: Optional filter fields (workspace_id, team_id, organization_id, approval_state).
        session: Open async console database session.
    Return:
        Formatted JSON array of matching ScheduledJobItem objects.
    """
    schedules = await read_schedule_items(session=session)
    ws_filter = optional_non_empty_str(value=arguments.get("workspace_id"))
    team_filter = optional_non_empty_str(value=arguments.get("team_id"))
    org_filter = optional_non_empty_str(value=arguments.get("organization_id"))
    state_filter = optional_non_empty_str(value=arguments.get("approval_state"))
    filtered: list[ScheduledJobItem] = [
        item
        for item in schedules
        if all(
            expected is None or expected == observed
            for expected, observed in (
                (ws_filter, item.workspace_id),
                (team_filter, item.team_id),
                (org_filter, item.organization_id),
                (state_filter, str(item.approval_state)),
            )
        )
    ]
    payload = [item.model_dump(mode="json", by_alias=True) for item in filtered]
    return json.dumps(payload, ensure_ascii=False, indent=2)


async def create_schedule_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling | None,
    schedule_runner: ConsoleScheduleRunner | None,
) -> str:
    """Create an autonomous schedule via MCP applying ScheduleApprovalPolicy.

    Args:
        arguments: Parsed MCP tool arguments for heterarchy_create_schedule.
        session: Open async console database session.
        orchestration_calling: Authenticated Orchestration caller.
        forge_calling: Optional authenticated Forge command caller.
        schedule_runner: Optional daemon runner woken on immediate approval.
    Return:
        Formatted JSON representation of the newly created ScheduledJobItem.
    """
    title = optional_non_empty_str(value=arguments.get("title"))
    action_kind = optional_non_empty_str(value=arguments.get("action_kind"))
    prompt = optional_non_empty_str(value=arguments.get("prompt"))
    if title is None or action_kind is None or prompt is None:
        raise console_invalid_error(message="title, action_kind, and prompt are required")

    now_ms = now_epoch_ms()
    ws_id, ws_name, ws_path = await resolve_mcp_project_binding(
        session=session,
        workspace_id=optional_non_empty_str(value=arguments.get("workspace_id")),
        workspace_name=optional_non_empty_str(value=arguments.get("workspace_name")),
        workspace_path=optional_non_empty_str(value=arguments.get("workspace_path")),
    )
    trigger = synthesize_mcp_trigger(arguments=arguments, existing_trigger=None, now_ms=now_ms)
    lead_spec, seat_a_spec, seat_b_spec = await resolve_default_active_models(
        orchestration_calling=orchestration_calling
    )
    full_access = optional_mcp_bool(arguments=arguments, key="full_access", default=False)
    dag_write = optional_mcp_bool(arguments=arguments, key="dag_write_access", default=False)
    normalized_kind = action_kind.lower()

    action: ScheduledAction
    if normalized_kind == "chat":
        chat_approval = (
            ConsoleChatApprovalModeEnum.FULL_ACCESS
            if full_access
            else ConsoleChatApprovalModeEnum.READ_ONLY
        )
        action = ScheduledChatAction(
            kind="chat",
            request=ConsoleChatRequest(
                thread_id=f"sched-chat-{uuid4().hex[:10]}",
                workspace_id=ws_id,
                workspace_name=ws_name,
                workspace_path=ws_path,
                message=prompt,
                model_id=lead_spec[1],
                provider=ConsoleCliProviderEnum(lead_spec[0]),
                effect=lead_spec[2],
                approval_mode=chat_approval,
            ),
        )
    elif normalized_kind == "discussion":
        max_rounds = optional_strict_int(value=arguments.get("discussion_max_rounds")) or 3
        action = ScheduledDiscussionAction(
            kind="discussion",
            request=CreateDiscussionRequest(
                requestId=str(uuid4()),
                goal=prompt,
                maxRounds=max_rounds,
                models=DiscussionModelsInputSchema(
                    moderator=DiscussionSeatSpecInputSchema(
                        id=lead_spec[1],
                        provider=DiscussionSeatProviderEnum(lead_spec[0]),
                        modelId=lead_spec[1],
                        effect=lead_spec[2],
                    ),
                    a=DiscussionSeatSpecInputSchema(
                        id=seat_a_spec[1],
                        provider=DiscussionSeatProviderEnum(seat_a_spec[0]),
                        modelId=seat_a_spec[1],
                        effect=seat_a_spec[2],
                    ),
                    b=DiscussionSeatSpecInputSchema(
                        id=seat_b_spec[1],
                        provider=DiscussionSeatProviderEnum(seat_b_spec[0]),
                        modelId=seat_b_spec[1],
                        effect=seat_b_spec[2],
                    ),
                ),
                workspaceId=ws_id,
                workspaceName=ws_name,
                workspacePath=ws_path,
            ),
        )
    elif normalized_kind == "dag":
        forge_scope = await resolve_dag_forge_scope(
            workspace_id=ws_id,
            workspace_path=ws_path,
            orchestration_calling=orchestration_calling,
            forge_calling=forge_calling,
        )
        ws_id = str(forge_scope.workspace_id)
        dag_approval = (
            ScheduleComposerApprovalModeEnum.FULL_ACCESS
            if full_access
            else (
                ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME
                if dag_write
                else ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL
            )
        )
        action = ScheduledDagAction(
            kind="dag",
            request=ScheduledDagRequest(
                scope=forge_scope,
                authority=None,
                count=3,
                provider=ConsoleCliProviderEnum(lead_spec[0]),
                model_id=lead_spec[1],
                effect=lead_spec[2],
                prompt=prompt,
                approval_mode=dag_approval,
                agent_slots=[],
                excluded_model_ids=[],
                workspace_host_path=ws_path,
                staged_dag_waves=False,
                autonomous_coordinator=True,
            ),
        )
    else:
        raise console_invalid_error(message="action_kind must be 'discussion', 'chat', or 'dag'")

    known_ids = {item.schedule_id for item in await load_schedules(session=session)}
    response = await create_schedule_entry(
        session=session,
        orchestration_calling=orchestration_calling,
        payload=CreateScheduleRequest(
            title=title,
            workspace_id=ws_id,
            workspace_name=ws_name,
            skill_package_id=optional_non_empty_str(value=arguments.get("skill_package_id")),
            trigger=trigger,
            action=action,
            frequency_label=optional_non_empty_str(value=arguments.get("frequency_label")),
            team_id=optional_non_empty_str(value=arguments.get("team_id")),
            team_name=optional_non_empty_str(value=arguments.get("team_name")),
            organization_id=optional_non_empty_str(value=arguments.get("organization_id")),
            created_by_kind=ScheduleCreatorKindEnum.AGENT_MCP,
            source_session_id=optional_non_empty_str(value=arguments.get("source_session_id")),
            inject_prior_summary=optional_mcp_bool(
                arguments=arguments, key="inject_prior_summary", default=True
            ),
            requires_ceo_approval=optional_mcp_bool(
                arguments=arguments, key="requires_ceo_approval", default=False
            ),
            escalation_reason=optional_non_empty_str(value=arguments.get("escalation_reason")),
        ),
    )
    created_item = next(
        (item for item in response.schedules if item.schedule_id not in known_ids),
        response.schedules[0],
    )
    if created_item.enabled and schedule_runner is not None:
        schedule_runner.wake()
    return json.dumps(
        created_item.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        indent=2,
    )


async def update_schedule_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    schedule_runner: ConsoleScheduleRunner | None,
) -> str:
    """Update an existing schedule via MCP while re-enforcing ScheduleApprovalPolicy.

    Args:
        arguments: Parsed MCP tool arguments for heterarchy_update_schedule.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller for the Organization check.
        schedule_runner: Optional daemon runner woken when updated schedule remains enabled.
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
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    if effective_enabled and schedule_runner is not None:
        schedule_runner.wake()
    schedules = await load_schedules(session=session)
    updated_item = next(item for item in schedules if item.schedule_id == schedule_id)
    return json.dumps(
        updated_item.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        indent=2,
    )


async def delete_schedule_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
) -> str:
    """Delete an existing schedule and its dependent occurrences via MCP.

    Args:
        arguments: Parsed MCP tool arguments containing schedule_id.
        session: Open async console database session.
    Return:
        Formatted JSON receipt confirming deletion.
    """
    schedule_id = optional_non_empty_str(value=arguments.get("schedule_id"))
    if schedule_id is None:
        raise console_invalid_error(message="schedule_id is required")
    existing = await session.get(ScheduleORM, schedule_id)
    if existing is None:
        raise console_not_found_error(message=f"Schedule '{schedule_id}' was not found")
    await delete_schedule_entry(session=session, schedule_id=schedule_id)
    return json.dumps({"deleted": True, "schedule_id": schedule_id}, ensure_ascii=False, indent=2)


async def run_schedule_now_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
    schedule_runner: ConsoleScheduleRunner | None,
) -> str:
    """Trigger immediate manual execution of an approved and enabled schedule via MCP.

    Args:
        arguments: Parsed MCP tool arguments containing schedule_id and optional request_id.
        session: Open async console database session.
        schedule_runner: Optional daemon runner woken immediately after admission.
    Return:
        Formatted JSON representation of the queued ScheduledOccurrenceItem.
    """
    schedule_id = optional_non_empty_str(value=arguments.get("schedule_id"))
    if schedule_id is None:
        raise console_invalid_error(message="schedule_id is required")
    raw_req_id = optional_non_empty_str(value=arguments.get("request_id"))
    request_uuid = UUID(raw_req_id) if raw_req_id is not None else uuid4()
    occurrence = await create_manual_occurrence(
        session=session,
        schedule_id=schedule_id,
        request_id=request_uuid,
        now_ms=now_epoch_ms(),
    )
    if schedule_runner is not None:
        schedule_runner.wake()
    return json.dumps(
        occurrence.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        indent=2,
    )
