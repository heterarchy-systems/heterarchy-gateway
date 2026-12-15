"""Heterarchy MCP tools served over Streamable HTTP, backed by PostgreSQL ORM state."""

import json
import logging
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_broker_app import load_broker_settings, probe_broker_settings
from app.console.application.hub.console_hub_app import (
    build_console_live_status,
    read_skill_package_items,
)
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.inner_dto.types.console_wire_types import (
    McpStatusSummaryWireDict,
)
from app.console.application.oauth_mcp.console_mcp_organization_governance_tools_app import (
    GET_TEAM_GOVERNANCE_DESCRIPTION,
    GET_TEAM_MOTION_DESCRIPTION,
    GET_TEAM_SUCCESSOR_SELECTION_DESCRIPTION,
    team_governance_input_schema,
    team_governance_mcp_tool,
    team_motion_input_schema,
    team_motion_mcp_tool,
    team_successor_selection_input_schema,
    team_successor_selection_mcp_tool,
)
from app.console.application.oauth_mcp.console_mcp_organization_mission_tools_app import (
    GET_TEAM_MISSION_DESCRIPTION,
    LIST_TEAM_MISSIONS_DESCRIPTION,
    list_team_missions_input_schema,
    list_team_missions_mcp_tool,
    team_mission_input_schema,
    team_mission_mcp_tool,
)
from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    list_organizations_input_schema,
    list_organizations_mcp_tool,
    organization_ledger_input_schema,
    organization_ledger_mcp_tool,
)
from app.console.application.oauth_mcp.console_mcp_schedule_tools_app import (
    create_schedule_input_schema,
    create_schedule_mcp_tool,
    delete_schedule_mcp_tool,
    list_schedules_input_schema,
    list_schedules_mcp_tool,
    run_schedule_now_mcp_tool,
    schedule_id_only_input_schema,
    update_schedule_input_schema,
    update_schedule_mcp_tool,
)
from app.console.application.oauth_mcp.tools.console_mcp_organization_mutation_tools_app import (
    create_organization_mcp_tool,
)
from app.console.application.oauth_mcp.tools.console_mcp_persona_org_registry import (
    PERSONA_ORG_TOOL_SCHEMAS,
    PERSONA_ORG_TOOLS,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpTextContent,
    McpToolCallResult,
    McpToolDefinition,
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments, ToolRunner
from app.console.utils.json_field_utils import optional_non_empty_str
from app.orchestration.application.organization.organization_leadership_app import (
    OrganizationLeadershipApplication,
)
from app.orchestration.application.organization.organization_team_app import (
    OrganizationTeamApplication,
)
from app.orchestration.schema.organization.orchestration_leadership_schema import (
    LeadershipViewResponse,
)
from app.orchestration.schema.organization.orchestration_team_schema import TeamPageResponse
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.filter_module.organization_filter import LeadershipViewFilter, TeamListFilter
from app.shared.ingredient_element.gateway.oauth_mcp_enums import HeterarchyMcpToolNameEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import validate_json_object

DEFAULT_WORKSPACE_ID = "workspace-0"
_LOGGER = logging.getLogger(__name__)


def _workspace_schema() -> McpToolInputSchema:
    """Input schema with an optional workspace_id argument.

    Args:
        None.
    Return:
        McpToolInputSchema.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "workspace_id": McpToolPropertySchema(
                type="string",
                description=f"Workspace identifier (default {DEFAULT_WORKSPACE_ID}).",
            )
        },
        required=[],
        additional_properties=False,
    )
    return result


def _empty_schema() -> McpToolInputSchema:
    """Input schema without arguments.

    Args:
        None.
    Return:
        McpToolInputSchema.
    """
    result = McpToolInputSchema(
        type="object", properties={}, required=[], additional_properties=False
    )
    return result


def _workspace_arg(*, arguments: ToolArguments) -> str:
    """Read the optional workspace_id argument.

    Args:
        arguments: Tool arguments.
    Return:
        Workspace identifier.
    """
    result = optional_non_empty_str(value=arguments.get("workspace_id")) or DEFAULT_WORKSPACE_ID
    return result


def _parse_canonical_workspace_uuid(*, workspace_id: str) -> UUID | None:
    """Parse a non-nil canonical lowercase UUID workspace identifier, or return None.

    Args:
        workspace_id: Raw workspace identifier from MCP tool arguments.
    Return:
        Parsed canonical non-nil UUID, or None for non-UUID default identifiers.
    """
    try:
        parsed = UUID(workspace_id)
    except ValueError:
        return None
    if parsed.int == 0 or str(parsed) != workspace_id:
        return None
    result = parsed
    return result


def _dump(
    value: BaseModel | list[BaseModel] | McpStatusSummaryWireDict | dict[str, JsonValue],
) -> str:
    """Render a model, model list or JSON object as pretty JSON text.

    Args:
        value: Value to render.
    Return:
        Indented JSON text.
    """
    if isinstance(value, BaseModel):
        payload: JsonValue = value.model_dump(mode="json", by_alias=True)
    elif isinstance(value, list):
        payload = [item.model_dump(mode="json", by_alias=True) for item in value]
    else:
        payload = validate_json_object(value=value)
    result = json.dumps(payload, ensure_ascii=False, indent=2)
    return result


async def _status_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """Summarize live Heterarchy status.

    Args:
        arguments: Tool arguments.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text.
    """
    workspace_id = _workspace_arg(arguments=arguments)
    live = await build_console_live_status(session=session, workspace_id=workspace_id)
    result = _dump(
        value=McpStatusSummaryWireDict(
            workspace_id=workspace_id,
            teams_count=live.teams_count,
            leaders=list(live.leader_names),
            open_elections_count=live.open_elections_count,
            open_proposals_count=live.open_proposals_count,
            schedules_count=live.schedules_count,
            enabled_schedules_count=live.enabled_schedules_count,
            skill_packages=list(live.skill_package_ids),
            broker_mode=live.broker_mode,
            broker_address=live.broker_address,
        )
    )
    return result


async def _teams_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """List durable Orchestration teams of a workspace.

    Args:
        arguments: Tool arguments.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text containing a list of live Team projections, or [] for non-UUID defaults.
    """
    workspace_id = _workspace_arg(arguments=arguments)
    parsed_workspace_id = _parse_canonical_workspace_uuid(workspace_id=workspace_id)
    if parsed_workspace_id is None:
        empty = _dump(value=[])
        return empty
    outcome = await OrganizationTeamApplication(calling=orchestration_calling).list_teams(
        workspace_id=parsed_workspace_id,
        filters=TeamListFilter(),
    )
    if outcome.body_kind is not UpstreamReplyKind.RESULT:
        raise RuntimeError(f"Orchestration rejected team list ({outcome.status_code})")
    page = TeamPageResponse.model_validate(outcome.response)
    result = _dump(value=list(page.items))
    return result


async def _elections_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """List active or recent Orchestration leader elections of a workspace.

    Args:
        arguments: Tool arguments.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text containing active/recent elections, or [] for non-UUID defaults.
    """
    workspace_id = _workspace_arg(arguments=arguments)
    parsed_workspace_id = _parse_canonical_workspace_uuid(workspace_id=workspace_id)
    if parsed_workspace_id is None:
        empty = _dump(value=[])
        return empty
    outcome = await OrganizationLeadershipApplication(
        calling=orchestration_calling
    ).fetch_leadership(
        workspace_id=parsed_workspace_id,
        filters=LeadershipViewFilter(),
    )
    if outcome.body_kind is not UpstreamReplyKind.RESULT:
        raise RuntimeError(f"Orchestration rejected leadership lookup ({outcome.status_code})")
    view = LeadershipViewResponse.model_validate(outcome.response)
    elections: list[BaseModel] = (
        [view.leadership.current_election]
        if view.leadership is not None and view.leadership.current_election is not None
        else []
    )
    result = _dump(value=elections)
    return result


async def _skill_packages_tool(
    _arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """List Skill Packages.

    Args:
        _arguments: Unused tool arguments.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text.
    """
    packages = await read_skill_package_items(session=session)
    result = _dump(value=list(packages))
    return result


async def _schedules_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """List schedules with optional workspace, team, and approval_state filters.

    Args:
        arguments: Tool arguments.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text.
    """
    result = await list_schedules_mcp_tool(arguments=arguments, session=session)
    return result


async def _broker_tool(
    _arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
) -> str:
    """Probe and report Broker connection status.

    Args:
        _arguments: Unused tool arguments.
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias for loopback TCP probes.
    Return:
        JSON text.
    """
    settings = await load_broker_settings(session=session)
    probed = await probe_broker_settings(
        settings=settings,
        sync_status="not requested",
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    result = _dump(value=probed)
    return result


_TOOL_SCHEMAS: dict[HeterarchyMcpToolNameEnum, McpToolInputSchema] = {
    HeterarchyMcpToolNameEnum.STATUS: _workspace_schema(),
    HeterarchyMcpToolNameEnum.LIST_TEAMS: _workspace_schema(),
    HeterarchyMcpToolNameEnum.LIST_ELECTIONS: _workspace_schema(),
    HeterarchyMcpToolNameEnum.LIST_SKILL_PACKAGES: _empty_schema(),
    HeterarchyMcpToolNameEnum.LIST_SCHEDULES: list_schedules_input_schema(),
    HeterarchyMcpToolNameEnum.CREATE_SCHEDULE: create_schedule_input_schema(),
    HeterarchyMcpToolNameEnum.UPDATE_SCHEDULE: update_schedule_input_schema(),
    HeterarchyMcpToolNameEnum.DELETE_SCHEDULE: schedule_id_only_input_schema(
        allow_request_id=False
    ),
    HeterarchyMcpToolNameEnum.RUN_SCHEDULE_NOW: schedule_id_only_input_schema(
        allow_request_id=True
    ),
    HeterarchyMcpToolNameEnum.BROKER_STATUS: _empty_schema(),
    HeterarchyMcpToolNameEnum.LIST_ORGANIZATIONS: list_organizations_input_schema(),
    HeterarchyMcpToolNameEnum.GET_ORGANIZATION_LEDGER: organization_ledger_input_schema(),
    HeterarchyMcpToolNameEnum.LIST_TEAM_MISSIONS: list_team_missions_input_schema(),
    HeterarchyMcpToolNameEnum.GET_TEAM_MISSION: team_mission_input_schema(),
    HeterarchyMcpToolNameEnum.GET_TEAM_GOVERNANCE: team_governance_input_schema(),
    HeterarchyMcpToolNameEnum.GET_TEAM_MOTION: team_motion_input_schema(),
    HeterarchyMcpToolNameEnum.GET_TEAM_SUCCESSOR_SELECTION: team_successor_selection_input_schema(),
    **PERSONA_ORG_TOOL_SCHEMAS,
}

_TOOLS: tuple[tuple[HeterarchyMcpToolNameEnum, str, ToolRunner | None], ...] = (
    (
        HeterarchyMcpToolNameEnum.STATUS,
        "Live Heterarchy overview: teams, leaders, open elections/proposals, schedules, "
        "Skill Packages and Broker topology.",
        _status_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_TEAMS,
        "List organization teams with members, roles, voter eligibility and elected leaders.",
        _teams_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_ELECTIONS,
        "List 5-minute SLA leader elections with candidates, ballots and frozen electorate "
        "digests.",
        _elections_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_SKILL_PACKAGES,
        "List PostgreSQL-persisted Skill Packages ($package triggers and member skills).",
        _skill_packages_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_SCHEDULES,
        "List workspace and team schedules with cron/once cadence, approval_state, and recent "
        "occurrence summaries (supports workspace_id, team_id, organization_id, approval_state "
        "filters).",
        _schedules_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.CREATE_SCHEDULE,
        "Create an autonomous recurring (cron) or one-shot (once) schedule for a Discussion "
        "meeting, CLI Chat check-in, or autonomous DAG run. Auto-activates routine meetings and "
        ">=60m DAGs; escalates full_access, <60m write DAGs, or requires_ceo_approval to CEO.",
        None,
    ),
    (
        HeterarchyMcpToolNameEnum.UPDATE_SCHEDULE,
        "Update an existing schedule's title, prompt, cron/once cadence, team assignment, or "
        "continuity settings while re-enforcing the differential CEO approval gate.",
        None,
    ),
    (
        HeterarchyMcpToolNameEnum.DELETE_SCHEDULE,
        "Delete an existing schedule and its occurrence history by schedule_id.",
        None,
    ),
    (
        HeterarchyMcpToolNameEnum.RUN_SCHEDULE_NOW,
        "Trigger immediate manual execution of an approved and enabled schedule by schedule_id.",
        None,
    ),
    (
        HeterarchyMcpToolNameEnum.BROKER_STATUS,
        "Probe the configured Broker single-node or cluster topology for live reachability.",
        _broker_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_ORGANIZATIONS,
        "List native Organizations (project-independent) with their Orchestrator, state and "
        "revision. Read-only.",
        list_organizations_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.GET_ORGANIZATION_LEDGER,
        "Read one native Organization ledger: capacity usage (teams/agents caps) and every Team "
        "with leadership and joined members. Read-only.",
        organization_ledger_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_TEAM_MISSIONS,
        LIST_TEAM_MISSIONS_DESCRIPTION,
        list_team_missions_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.GET_TEAM_MISSION,
        GET_TEAM_MISSION_DESCRIPTION,
        team_mission_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.GET_TEAM_GOVERNANCE,
        GET_TEAM_GOVERNANCE_DESCRIPTION,
        team_governance_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.GET_TEAM_MOTION,
        GET_TEAM_MOTION_DESCRIPTION,
        team_motion_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.GET_TEAM_SUCCESSOR_SELECTION,
        GET_TEAM_SUCCESSOR_SELECTION_DESCRIPTION,
        team_successor_selection_mcp_tool,
    ),
    *PERSONA_ORG_TOOLS,
)

MCP_TOOL_NAMES: tuple[str, ...] = tuple(name.value for name, _desc, _run in _TOOLS)


def list_mcp_tools() -> list[McpToolDefinition]:
    """Describe every Heterarchy MCP tool.

    Args:
        None.
    Return:
        Tool definitions.
    """
    result = [
        McpToolDefinition(
            name=name.value,
            description=description,
            input_schema=_TOOL_SCHEMAS[name],
        )
        for name, description, _run in _TOOLS
    ]
    return result


def mcp_tool_exists(name: str) -> bool:
    """Report whether a tool name is served.

    Args:
        name: Tool name.
    Return:
        True when the tool exists.
    """
    result = name in MCP_TOOL_NAMES
    return result


async def call_mcp_tool(
    *,
    name: str,
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
    forge_calling: ForgeCalling | None = None,
    schedule_runner: ConsoleScheduleRunner | None = None,
    database: ConsoleDatabase | None = None,
    lock_registry: KeyedProjectLockRegistry | None = None,
) -> McpToolCallResult:
    """Execute one Heterarchy MCP tool.

    Args:
        name: Existing tool name.
        arguments: Tool arguments.
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias for loopback TCP probes.
        forge_calling: Optional Forge caller for DAG schedule and Organization scope resolution.
        schedule_runner: Optional ConsoleScheduleRunner to wake after schedule mutations.
        database: Optional application-scoped ConsoleDatabase owner for Organization creation.
        lock_registry: Optional project/workspace lock registry for Organization creation.
    Return:
        McpToolCallResult; tool failures are reported with isError instead of raising.
    """
    tool_enum, _desc, runner = next(entry for entry in _TOOLS if entry[0].value == name)
    try:
        if tool_enum is HeterarchyMcpToolNameEnum.CREATE_SCHEDULE:
            text = await create_schedule_mcp_tool(
                arguments=arguments,
                session=session,
                orchestration_calling=orchestration_calling,
                forge_calling=forge_calling,
                schedule_runner=schedule_runner,
            )
        elif tool_enum is HeterarchyMcpToolNameEnum.UPDATE_SCHEDULE:
            text = await update_schedule_mcp_tool(
                arguments=arguments,
                session=session,
                orchestration_calling=orchestration_calling,
                schedule_runner=schedule_runner,
            )
        elif tool_enum is HeterarchyMcpToolNameEnum.DELETE_SCHEDULE:
            text = await delete_schedule_mcp_tool(arguments=arguments, session=session)
        elif tool_enum is HeterarchyMcpToolNameEnum.RUN_SCHEDULE_NOW:
            text = await run_schedule_now_mcp_tool(
                arguments=arguments,
                session=session,
                schedule_runner=schedule_runner,
            )
        elif tool_enum is HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION:
            text = await create_organization_mcp_tool(
                arguments=arguments,
                database=database,
                lock_registry=lock_registry,
                forge_calling=forge_calling,
                orchestration_calling=orchestration_calling,
            )
        elif runner is _broker_tool:
            text = await _broker_tool(
                arguments,
                session,
                orchestration_calling,
                broker_probe_loopback_host=broker_probe_loopback_host,
            )
        elif runner is not None:
            text = await runner(arguments, session, orchestration_calling)
        else:
            raise RuntimeError(f"Tool '{name}' has no bound handler")
    except OrchestrationExcept as upstream_error:
        await session.rollback()
        rejected = McpToolCallResult(
            content=[
                McpTextContent(
                    type="text",
                    text=(
                        f"{name} rejected by Orchestration ({upstream_error.status_code} "
                        f"{upstream_error.code}): {upstream_error.message[:500]}"
                    ),
                )
            ],
            is_error=True,
        )
        return rejected
    except BaseExcept as gateway_error:
        await session.rollback()
        return McpToolCallResult(
            content=[
                McpTextContent(
                    type="text",
                    text=(
                        f"{name} rejected ({gateway_error.status_code} {gateway_error.code}): "
                        f"{gateway_error.message[:500]}"
                    ),
                )
            ],
            is_error=True,
        )
    except (HTTPException, ValidationError, ValueError) as validation_error:
        await session.rollback()
        detail = (
            validation_error.detail
            if isinstance(validation_error, HTTPException)
            and isinstance(validation_error.detail, str)
            else str(validation_error)
        )
        return McpToolCallResult(
            content=[McpTextContent(type="text", text=f"{name} rejected: {detail[:500]}")],
            is_error=True,
        )
    except Exception:
        await session.rollback()
        _LOGGER.warning("MCP tool '%s' execution failed", name, exc_info=True)
        failed = McpToolCallResult(
            content=[McpTextContent(type="text", text=f"{name} failed due to an internal error")],
            is_error=True,
        )
        return failed
    result = McpToolCallResult(content=[McpTextContent(type="text", text=text)], is_error=False)
    return result
