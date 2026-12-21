"""Workspace scope, model catalog, and trigger synthesis helpers for MCP schedule tools."""

from __future__ import annotations

import base64
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.schedule.console_schedule_continuity_app import (
    parse_canonical_non_nil_uuid,
)
from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_schema import CreateDiscussionRequest
from app.console.schema.hub.console_schedule_schema import (
    ScheduleCronTrigger,
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDagRequest,
    ScheduledDiscussionAction,
    ScheduleOnceTrigger,
    ScheduleTrigger,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.json_field_utils import optional_non_empty_str, optional_strict_int
from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandFailureEnvelopeDto
from app.forge.schema.envelope.forge_envelope_schema import ForgeLocator, ForgeWorkspaceScope
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListPayload,
    ForgeLocationListRequest,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
)
from app.orchestration.application.autonomy.autonomy_scope_app import AutonomyScopeApplication
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    WorkspaceInventoryEntryStatusEnum,
)
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleComposerApprovalModeEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import DagSettlementModeEnum


def optional_mcp_bool(*, arguments: ToolArguments, key: str, default: bool) -> bool:
    """Read an optional strict boolean argument from MCP ToolArguments.

    Args:
        arguments: Parsed JSON object passed to the MCP tool call.
        key: Property key to inspect.
        default: Default boolean returned when omitted or non-boolean.
    Return:
        Boolean value for the requested argument key.
    """
    raw = arguments.get(key)
    if isinstance(raw, bool):
        return raw
    return default


def _decode_hf1_relative_root(*, locator: str, fallback_path: str | None) -> str:
    """Decode the base64url relative_root segment from an hf1 Forge locator string.

    Args:
        locator: Canonical Forge workspace locator string.
        fallback_path: Optional local host directory path used when locator is non-hf1.
    Return:
        Decoded relative_root token for ForgeLocator validation.
    """
    parts = locator.split(":", 3)
    if len(parts) == 4 and parts[0] == "hf1" and parts[3]:
        encoded = parts[3]
        padding = "=" * (-len(encoded) % 4)
        try:
            decoded = base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii")).decode(
                "utf-8"
            )
            if decoded.strip():
                return decoded
        except ValueError, UnicodeDecodeError:
            pass
    if fallback_path is not None and fallback_path.strip():
        return Path(fallback_path.strip()).name or "repo"
    return "repo"


async def resolve_mcp_project_binding(
    *,
    session: AsyncSession,
    workspace_id: str | None,
    workspace_name: str | None,
    workspace_path: str | None,
) -> tuple[str | None, str, str | None]:
    """Match an optional workspace ID or host path against persisted ConsoleProjectORM records.

    Args:
        session: Open async console database session.
        workspace_id: Optional caller-supplied workspace or project identifier.
        workspace_name: Optional caller-supplied workspace display name.
        workspace_path: Optional caller-supplied host directory path.
    Return:
        Tuple of resolved (workspace_id, workspace_name, workspace_path).
    """
    project: ConsoleProjectORM | None = None
    if workspace_id is not None:
        project = await session.scalar(
            select(ConsoleProjectORM)
            .where(
                (ConsoleProjectORM.project_id == workspace_id)
                | (ConsoleProjectORM.adopted_workspace_id == workspace_id)
            )
            .limit(1)
        )
    if project is None and workspace_path is not None:
        project = await session.scalar(
            select(ConsoleProjectORM).where(ConsoleProjectORM.host_path == workspace_path).limit(1)
        )
    if project is not None:
        resolved_id = project.adopted_workspace_id or workspace_id or project.project_id
        resolved_name = workspace_name or project.display_name
        resolved_path = workspace_path or project.host_path
        return (resolved_id, resolved_name, resolved_path)
    return (
        workspace_id,
        workspace_name or (workspace_id or "General"),
        workspace_path,
    )


async def resolve_dag_forge_scope(
    *,
    workspace_id: str | None,
    workspace_path: str | None,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling | None,
) -> ForgeWorkspaceScope:
    """Resolve an exact ForgeWorkspaceScope for a DAG schedule from Orchestration or Forge.

    Args:
        workspace_id: Candidate canonical workspace UUID string.
        workspace_path: Optional local host path hint.
        orchestration_calling: Authenticated Orchestration caller.
        forge_calling: Optional authenticated Forge command caller.
    Return:
        Validated ForgeWorkspaceScope ready for ScheduledDagRequest.
    """
    ws_uuid = parse_canonical_non_nil_uuid(raw_value=workspace_id)
    if ws_uuid is None:
        raise console_invalid_error(
            message="DAG schedules require a valid canonical workspace_id UUID"
        )
    try:
        scope_outcome = await AutonomyScopeApplication(
            orchestration_calling=orchestration_calling
        ).fetch_workspace_scope(workspace_id=ws_uuid)
        if scope_outcome.body_kind is UpstreamReplyKind.RESULT:
            scope_dict = scope_outcome.response.get("scope")
            if isinstance(scope_dict, dict):
                loc_id = UUID(scope_dict["locationId"])
                loc_rev = scope_dict["locationRevision"]
                ws_rev = scope_dict["workspaceRevision"]
                rel_root = _decode_hf1_relative_root(
                    locator=scope_dict["locator"],
                    fallback_path=workspace_path,
                )
                return ForgeWorkspaceScope(
                    workspace_id=ws_uuid,
                    workspace_revision=ws_rev,
                    locator=ForgeLocator(
                        location_id=loc_id,
                        expected_revision=loc_rev,
                        relative_root=rel_root,
                    ),
                )
    except BaseExcept, RuntimeError, ValueError, KeyError:
        pass

    if forge_calling is not None:
        loc_outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_locations(
            request=ForgeLocationListRequest(
                forge_api=1,
                request_id=uuid4(),
                op=ForgeCommandOpEnum.LOCATION_LIST,
                payload=ForgeLocationListPayload(),
            )
        )
        if not isinstance(loc_outcome.response, ForgeCommandFailureEnvelopeDto):
            for loc in loc_outcome.response.result["entries"]:
                loc_uuid = loc["location_id"]
                loc_rev = loc["revision"]
                inv_outcome = await ForgeInventoryApplication(
                    forge_calling=forge_calling
                ).read_workspace_inventory(
                    request=ForgeWorkspaceInventoryRequest(
                        forge_api=1,
                        request_id=uuid4(),
                        op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
                        payload=ForgeWorkspaceInventoryPayload(
                            location_id=loc_uuid,
                            expected_revision=loc_rev,
                        ),
                    )
                )
                if isinstance(inv_outcome.response, ForgeCommandFailureEnvelopeDto):
                    continue
                inv_res = inv_outcome.response.result
                observed_loc_rev = inv_res["location_revision"]
                for entry in inv_res["entries"]:
                    if (
                        entry["status"] == WorkspaceInventoryEntryStatusEnum.REGISTERED
                        and entry["workspace"]["workspace_id"] == ws_uuid
                    ):
                        rel_root = _decode_hf1_relative_root(
                            locator=entry["locator"],
                            fallback_path=workspace_path,
                        )
                        return ForgeWorkspaceScope(
                            workspace_id=ws_uuid,
                            workspace_revision=entry["workspace"]["workspace_revision"],
                            locator=ForgeLocator(
                                location_id=loc_uuid,
                                expected_revision=observed_loc_rev,
                                relative_root=rel_root,
                            ),
                        )
    raise console_invalid_error(
        message=f"Could not resolve registered Forge/Orchestration scope for workspace '{ws_uuid}'"
    )


def synthesize_mcp_trigger(
    *,
    arguments: ToolArguments,
    existing_trigger: ScheduleTrigger | None,
    now_ms: int,
) -> ScheduleTrigger:
    """Synthesize a validated ScheduleCronTrigger or ScheduleOnceTrigger from MCP arguments.

    Args:
        arguments: Parsed JSON arguments passed to create or update MCP tools.
        existing_trigger: Optional persisted ScheduleTrigger used for partial updates.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Validated ScheduleTrigger union instance.
    """
    timezone = (
        optional_non_empty_str(value=arguments.get("timezone"))
        or (existing_trigger.timezone if existing_trigger is not None else None)
        or "Asia/Seoul"
    )
    raw_kind = optional_non_empty_str(value=arguments.get("trigger_kind"))
    cron_expr = optional_non_empty_str(value=arguments.get("cron_expression"))
    offset_mins = optional_strict_int(value=arguments.get("offset_minutes"))
    run_at_ms = optional_strict_int(value=arguments.get("run_at_ms"))

    if raw_kind is None:
        if cron_expr is not None:
            trigger_kind = "cron"
        elif offset_mins is not None or run_at_ms is not None:
            trigger_kind = "once"
        elif existing_trigger is not None:
            trigger_kind = existing_trigger.kind
        else:
            trigger_kind = "once"
    else:
        trigger_kind = raw_kind.lower()

    if trigger_kind == "cron":
        effective_cron = cron_expr or (
            existing_trigger.cron_expression
            if existing_trigger is not None and existing_trigger.kind == "cron"
            else None
        )
        if effective_cron is None:
            raise console_invalid_error(
                message="cron_expression is required when trigger_kind is 'cron'"
            )
        return ScheduleCronTrigger(
            kind="cron",
            cron_expression=effective_cron,
            timezone=timezone,
        )
    if trigger_kind == "once":
        if run_at_ms is not None:
            due_ms = run_at_ms
        elif offset_mins is not None:
            due_ms = now_ms + max(1, offset_mins) * 60_000
        elif existing_trigger is not None and existing_trigger.kind == "once":
            due_ms = existing_trigger.run_at_ms
        else:
            due_ms = now_ms + 60 * 60_000
        return ScheduleOnceTrigger(kind="once", run_at_ms=due_ms, timezone=timezone)
    raise console_invalid_error(message="trigger_kind must be 'once' or 'cron'")


def patch_action_for_mcp_update(
    *,
    existing_action: ScheduledAction,
    arguments: ToolArguments,
) -> ScheduledAction:
    """Apply prompt and permission updates onto an existing ScheduledAction snapshot.

    Args:
        existing_action: Validated persisted ScheduledAction union member.
        arguments: Parsed MCP update arguments.
    Return:
        Updated ScheduledAction preserving immutable action fields.
    """
    new_prompt = optional_non_empty_str(value=arguments.get("prompt"))
    has_full = "full_access" in arguments and isinstance(arguments.get("full_access"), bool)
    has_write = "dag_write_access" in arguments and isinstance(
        arguments.get("dag_write_access"), bool
    )
    full_access = bool(arguments.get("full_access")) if has_full else False
    dag_write = bool(arguments.get("dag_write_access")) if has_write else False

    if isinstance(existing_action, ScheduledChatAction):
        req = existing_action.request
        chat_approval = (
            (
                ConsoleChatApprovalModeEnum.FULL_ACCESS
                if full_access
                else ConsoleChatApprovalModeEnum.READ_ONLY
            )
            if has_full
            else req.approval_mode
        )
        updated_chat = ConsoleChatRequest(
            thread_id=req.thread_id,
            workspace_id=req.workspace_id,
            workspace_name=req.workspace_name,
            workspace_path=req.workspace_path,
            message=new_prompt or req.message,
            model_id=req.model_id,
            provider=req.provider,
            effect=req.effect,
            fast_mode=req.fast_mode,
            enable_web_search=req.enable_web_search,
            approval_mode=chat_approval,
            attached_skills=req.attached_skills,
            image_paths=req.image_paths,
        )
        return ScheduledChatAction(kind="chat", request=updated_chat)
    if isinstance(existing_action, ScheduledDiscussionAction):
        req_disc = existing_action.request
        updated_disc = CreateDiscussionRequest(
            requestId=req_disc.request_id,
            goal=new_prompt or req_disc.goal,
            presetId=req_disc.preset_id,
            contextPreset=req_disc.context_preset,
            maxRounds=req_disc.max_rounds,
            round1Mode=req_disc.round1_mode,
            models=req_disc.models,
            participants=req_disc.participants,
            moderatorSystemPromptId=req_disc.moderator_system_prompt_id,
            referenceScope=req_disc.reference_scope,
            totalCallBudget=req_disc.total_call_budget,
            maxConcurrency=req_disc.max_concurrency,
            enableWebSearch=req_disc.enable_web_search,
            enableUiMockups=req_disc.enable_ui_mockups,
            attachedSkills=req_disc.attached_skills,
            workspaceId=req_disc.workspace_id,
            workspaceName=req_disc.workspace_name,
            workspacePath=req_disc.workspace_path,
            personas=req_disc.personas,
            imagePaths=req_disc.image_paths,
        )
        return ScheduledDiscussionAction(kind="discussion", request=updated_disc)
    req_dag = existing_action.request
    if has_full or has_write:
        dag_approval: ScheduleComposerApprovalModeEnum | None = (
            ScheduleComposerApprovalModeEnum.FULL_ACCESS
            if full_access
            else (
                ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME
                if dag_write
                else ScheduleComposerApprovalModeEnum.ASK_FOR_APPROVAL
            )
        )
    else:
        dag_approval = req_dag.approval_mode
    raw_settlement = optional_non_empty_str(value=arguments.get("settlement_mode"))
    if raw_settlement is None:
        updated_settlement: DagSettlementModeEnum | None = req_dag.settlement_mode
    else:
        try:
            updated_settlement = DagSettlementModeEnum(raw_settlement)
        except ValueError as err:
            raise console_invalid_error(
                message=(
                    "settlement_mode must be 'FORGE_WORKTREE_COMMIT' or "
                    "'STRUCTURED_DECISION_RECEIPT'"
                )
            ) from err
    updated_ceo_delegation = (
        arguments["ceo_full_delegation"]
        if "ceo_full_delegation" in arguments
        and isinstance(arguments.get("ceo_full_delegation"), bool)
        else req_dag.ceo_full_delegation
    )
    updated_allow_degraded = (
        arguments["allow_degraded_ceo_settlement"]
        if "allow_degraded_ceo_settlement" in arguments
        and isinstance(arguments.get("allow_degraded_ceo_settlement"), bool)
        else req_dag.allow_degraded_ceo_settlement
    )
    updated_dag = ScheduledDagRequest(
        scope=req_dag.scope,
        authority=req_dag.authority,
        count=req_dag.count,
        provider=req_dag.provider,
        model_id=req_dag.model_id,
        effect=req_dag.effect,
        prompt=new_prompt or req_dag.prompt,
        approval_mode=dag_approval,
        agent_slots=req_dag.agent_slots,
        excluded_model_ids=req_dag.excluded_model_ids,
        workspace_host_path=req_dag.workspace_host_path,
        staged_dag_waves=req_dag.staged_dag_waves,
        autonomous_coordinator=req_dag.autonomous_coordinator,
        settlement_mode=updated_settlement,
        ceo_full_delegation=updated_ceo_delegation,
        allow_degraded_ceo_settlement=updated_allow_degraded,
    )
    return ScheduledDagAction(kind="dag", request=updated_dag)
