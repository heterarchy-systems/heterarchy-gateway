"""Streamable HTTP MCP schedule listing, creation, deletion, and run-now tools."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_schedule_app import (
    create_schedule_entry,
    delete_schedule_entry,
    load_schedules,
    read_schedule_items,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.hub.console_scheduled_run_app import create_manual_occurrence
from app.console.application.hub.schedule.console_schedule_intent_app import (
    ScheduleTeamTarget,
    resolve_schedule_team_target,
)
from app.console.application.hub.schedule.console_schedule_native_team_app import (
    NativeTeamTarget,
    resolve_disabled_cli_model_ids,
    resolve_native_team_roster,
)
from app.console.application.hub.schedule.console_schedule_team_app import fetch_profiles_by_id
from app.console.application.hub.schedule.organizer.console_schedule_organizer_app import (
    ResolvedScheduleOrganizer,
    extract_strict_profile_model,
    resolve_dag_caller_profile_id,
    resolve_organization_schedule_organizer,
    resolve_standalone_schedule_organizer,
)
from app.console.application.oauth_mcp.console_mcp_schedule_helpers_app import (
    optional_mcp_bool,
    resolve_dag_forge_scope,
    resolve_mcp_project_binding,
    synthesize_mcp_trigger,
)
from app.console.application.oauth_mcp.tools.console_mcp_schedule_update_tool_app import (
    parse_mcp_on_parked_policy,
)
from app.console.database.console_hub_orm import ScheduleORM
from app.console.exceptions.console_exceptions import (
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_request_schema import (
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
    ScheduleComposerApprovalModeEnum,
    ScheduleCreatorKindEnum,
    ScheduleOnParkedPolicyEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import DagSettlementModeEnum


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


async def _resolve_mcp_schedule_organizer_specs(
    *,
    arguments: ToolArguments,
    orchestration_calling: OrchestrationCalling,
    workspace_id: str | None,
    team_target: ScheduleTeamTarget,
    action_kind: str,
    enabled_map: dict[str, bool],
) -> tuple[
    str | None,
    ResolvedScheduleOrganizer | None,
    tuple[str, str, str],
    tuple[str, str, str],
    tuple[str, str, str],
]:
    """Resolve the schedule organizer and lead/debater model specs from ledger or arguments."""
    requested_organizer_pid = optional_non_empty_str(value=arguments.get("organizer_profile_id"))
    if requested_organizer_pid is None:
        caller_pid = await resolve_dag_caller_profile_id(
            calling=orchestration_calling,
            workspace_id=workspace_id,
            caller_dag_run_id=(
                optional_non_empty_str(value=arguments.get("caller_dag_run_id"))
                or optional_non_empty_str(value=arguments.get("source_session_id"))
            ),
            caller_dag_member_id=optional_non_empty_str(
                value=arguments.get("caller_dag_member_id")
            ),
        )
        if caller_pid is not None:
            requested_organizer_pid = str(caller_pid)

    if team_target.organization_id is not None and team_target.team_id is not None:
        org_uuid = UUID(team_target.organization_id)
        team_uuid = UUID(team_target.team_id)
        resolved_organizer = await resolve_organization_schedule_organizer(
            calling=orchestration_calling,
            organization_id=org_uuid,
            team_id=team_uuid,
            requested_organizer_profile_id=requested_organizer_pid,
            enabled_map=enabled_map,
            for_preflight=False,
        )
        lead_spec = (
            resolved_organizer.provider,
            resolved_organizer.model_id,
            resolved_organizer.effect,
        )
        seat_a_spec = lead_spec
        seat_b_spec = lead_spec
        if action_kind.lower() == "discussion":
            roster = await resolve_native_team_roster(
                calling=orchestration_calling,
                target=NativeTeamTarget(organization_id=org_uuid, team_id=team_uuid),
                organizer_profile_id=str(resolved_organizer.profile_id),
            )
            member_pids = {seat.profile_id for seat in roster.members[:2]}
            if member_pids:
                member_profiles = await fetch_profiles_by_id(
                    calling=orchestration_calling,
                    profile_ids=member_pids,
                )
                extracted = [
                    spec
                    for seat in roster.members[:2]
                    if (
                        spec := extract_strict_profile_model(
                            profile=member_profiles.get(seat.profile_id)
                        )
                    )
                    is not None
                ]
                if len(extracted) >= 1:
                    seat_a_spec = (
                        extracted[0].provider,
                        extracted[0].model_id,
                        extracted[0].effect,
                    )
                if len(extracted) >= 2:
                    seat_b_spec = (
                        extracted[1].provider,
                        extracted[1].model_id,
                        extracted[1].effect,
                    )
                elif len(extracted) == 1:
                    seat_b_spec = seat_a_spec
        return (requested_organizer_pid, resolved_organizer, lead_spec, seat_a_spec, seat_b_spec)

    lead_spec, standalone_organizer = await resolve_standalone_schedule_organizer(
        calling=orchestration_calling,
        requested_organizer_profile_id=requested_organizer_pid,
        explicit_provider=optional_non_empty_str(value=arguments.get("provider")),
        explicit_model_id=optional_non_empty_str(value=arguments.get("model_id")),
        explicit_effect=optional_non_empty_str(value=arguments.get("effect")),
        enabled_map=enabled_map,
    )
    return (requested_organizer_pid, standalone_organizer, lead_spec, lead_spec, lead_spec)


async def _build_mcp_scheduled_action(
    *,
    arguments: ToolArguments,
    action_kind: str,
    prompt: str,
    ws_id: str | None,
    ws_name: str,
    ws_path: str | None,
    lead_spec: tuple[str, str, str],
    seat_a_spec: tuple[str, str, str],
    seat_b_spec: tuple[str, str, str],
    disabled_model_ids: tuple[str, ...],
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
) -> tuple[ScheduledAction, str | None]:
    """Construct the typed ScheduledAction payload and return any resolved Forge workspace ID."""
    full_access = optional_mcp_bool(arguments=arguments, key="full_access", default=False)
    dag_write = optional_mcp_bool(arguments=arguments, key="dag_write_access", default=False)
    normalized_kind = action_kind.lower()

    if normalized_kind == "chat":
        chat_approval = (
            ConsoleChatApprovalModeEnum.FULL_ACCESS
            if full_access
            else ConsoleChatApprovalModeEnum.READ_ONLY
        )
        return (
            ScheduledChatAction(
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
            ),
            ws_id,
        )
    if normalized_kind == "discussion":
        max_rounds = optional_strict_int(value=arguments.get("discussion_max_rounds")) or 3
        return (
            ScheduledDiscussionAction(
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
            ),
            ws_id,
        )
    if normalized_kind == "dag":
        forge_scope = await resolve_dag_forge_scope(
            workspace_id=ws_id,
            workspace_path=ws_path,
            orchestration_calling=orchestration_calling,
            forge_calling=forge_calling,
        )
        resolved_ws_id = str(forge_scope.workspace_id)
        dag_approval = (
            ScheduleComposerApprovalModeEnum.FULL_ACCESS
            if full_access
            else (
                ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME
                if dag_write
                else ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL
            )
        )
        dag_excluded = [item for item in disabled_model_ids if item != lead_spec[1]]
        raw_settlement_mode = optional_non_empty_str(value=arguments.get("settlement_mode"))
        settlement_mode: DagSettlementModeEnum | None = None
        if raw_settlement_mode is not None:
            try:
                settlement_mode = DagSettlementModeEnum(raw_settlement_mode)
            except ValueError as err:
                raise console_invalid_error(
                    message=(
                        "settlement_mode must be 'FORGE_WORKTREE_COMMIT' or "
                        "'STRUCTURED_DECISION_RECEIPT'"
                    )
                ) from err
        ceo_full_delegation = (
            arguments["ceo_full_delegation"]
            if "ceo_full_delegation" in arguments
            and isinstance(arguments.get("ceo_full_delegation"), bool)
            else None
        )
        allow_degraded = (
            arguments["allow_degraded_ceo_settlement"]
            if "allow_degraded_ceo_settlement" in arguments
            and isinstance(arguments.get("allow_degraded_ceo_settlement"), bool)
            else None
        )
        return (
            ScheduledDagAction(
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
                    excluded_model_ids=dag_excluded,
                    workspace_host_path=ws_path,
                    staged_dag_waves=False,
                    autonomous_coordinator=True,
                    settlement_mode=settlement_mode,
                    ceo_full_delegation=ceo_full_delegation,
                    allow_degraded_ceo_settlement=allow_degraded,
                ),
            ),
            resolved_ws_id,
        )
    raise console_invalid_error(message="action_kind must be 'discussion', 'chat', or 'dag'")


async def create_schedule_mcp_tool(
    *,
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    schedule_runner: ConsoleScheduleRunner,
) -> str:
    """Create an autonomous schedule via MCP applying ScheduleApprovalPolicy.

    Args:
        arguments: Parsed MCP tool arguments for heterarchy_create_schedule.
        session: Open async console database session.
        orchestration_calling: Authenticated Orchestration caller.
        forge_calling: Authenticated Forge command caller.
        schedule_runner: Daemon runner woken on immediate approval.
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
    enabled_map, disabled_model_ids = await resolve_disabled_cli_model_ids(
        orchestration_calling=orchestration_calling,
        session=session,
    )
    team_target = resolve_schedule_team_target(
        team_id=optional_non_empty_str(value=arguments.get("team_id")),
        organization_id=optional_non_empty_str(value=arguments.get("organization_id")),
    )
    (
        requested_organizer_pid,
        resolved_organizer,
        lead_spec,
        seat_a_spec,
        seat_b_spec,
    ) = await _resolve_mcp_schedule_organizer_specs(
        arguments=arguments,
        orchestration_calling=orchestration_calling,
        workspace_id=ws_id,
        team_target=team_target,
        action_kind=action_kind,
        enabled_map=enabled_map,
    )
    action, ws_id = await _build_mcp_scheduled_action(
        arguments=arguments,
        action_kind=action_kind,
        prompt=prompt,
        ws_id=ws_id,
        ws_name=ws_name,
        ws_path=ws_path,
        lead_spec=lead_spec,
        seat_a_spec=seat_a_spec,
        seat_b_spec=seat_b_spec,
        disabled_model_ids=disabled_model_ids,
        orchestration_calling=orchestration_calling,
        forge_calling=forge_calling,
    )
    on_parked_policy = parse_mcp_on_parked_policy(
        raw_value=optional_non_empty_str(value=arguments.get("on_parked")),
        default=ScheduleOnParkedPolicyEnum.SKIP,
    )
    max_tick_duration = optional_strict_int(value=arguments.get("max_tick_duration_seconds"))
    max_failures_arg = optional_strict_int(value=arguments.get("max_consecutive_failures"))
    forced_audit_arg = optional_strict_int(value=arguments.get("forced_full_audit_every_k"))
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
            team_id=team_target.team_id,
            team_name=optional_non_empty_str(value=arguments.get("team_name")),
            organization_id=team_target.organization_id,
            organizer_profile_id=requested_organizer_pid,
            organizer_name=(
                resolved_organizer.display_name
                if resolved_organizer is not None and requested_organizer_pid is not None
                else None
            ),
            organizer_role=(
                resolved_organizer.role
                if resolved_organizer is not None and requested_organizer_pid is not None
                else None
            ),
            created_by_kind=ScheduleCreatorKindEnum.AGENT_MCP,
            source_session_id=optional_non_empty_str(value=arguments.get("source_session_id")),
            inject_prior_summary=optional_mcp_bool(
                arguments=arguments, key="inject_prior_summary", default=True
            ),
            requires_ceo_approval=optional_mcp_bool(
                arguments=arguments, key="requires_ceo_approval", default=False
            ),
            escalation_reason=optional_non_empty_str(value=arguments.get("escalation_reason")),
            on_parked=on_parked_policy,
            max_tick_duration_seconds=max_tick_duration,
            max_consecutive_failures=max_failures_arg if max_failures_arg is not None else 3,
            forced_full_audit_every_k=forced_audit_arg,
        ),
    )
    created_item = next(
        (item for item in response.schedules if item.schedule_id not in known_ids),
        response.schedules[0],
    )
    if created_item.enabled:
        schedule_runner.wake()
    return json.dumps(
        created_item.model_dump(mode="json", by_alias=True),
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
    schedule_runner: ConsoleScheduleRunner,
) -> str:
    """Trigger immediate manual execution of an approved and enabled schedule via MCP.

    Args:
        arguments: Parsed MCP tool arguments containing schedule_id and optional request_id.
        session: Open async console database session.
        schedule_runner: Daemon runner woken immediately after admission.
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
    schedule_runner.wake()
    return json.dumps(
        occurrence.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        indent=2,
    )
