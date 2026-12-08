"""Heterarchy MCP tools served over Streamable HTTP, backed by PostgreSQL ORM state."""

import json
import logging
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_broker_app import load_broker_settings, probe_broker_settings
from app.console.application.hub.console_hub_app import (
    build_console_live_status,
    read_skill_package_items,
)
from app.console.application.hub.console_schedule_app import read_schedule_items
from app.console.application.inner_dto.types.console_wire_types import (
    McpStatusSummaryWireDict,
)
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
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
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
    _arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """List schedules.

    Args:
        _arguments: Unused tool arguments.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text.
    """
    schedules = await read_schedule_items(session=session)
    result = _dump(value=list(schedules))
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


_TOOLS: tuple[tuple[HeterarchyMcpToolNameEnum, str, bool, ToolRunner], ...] = (
    (
        HeterarchyMcpToolNameEnum.STATUS,
        "Live Heterarchy overview: teams, leaders, open elections/proposals, schedules, "
        "Skill Packages and Broker topology.",
        True,
        _status_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_TEAMS,
        "List organization teams with members, roles, voter eligibility and elected leaders.",
        True,
        _teams_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_ELECTIONS,
        "List 5-minute SLA leader elections with candidates, ballots and frozen electorate "
        "digests.",
        True,
        _elections_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_SKILL_PACKAGES,
        "List PostgreSQL-persisted Skill Packages ($package triggers and member skills).",
        False,
        _skill_packages_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_SCHEDULES,
        "List workspace schedules with cron cadence and last run status.",
        False,
        _schedules_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.BROKER_STATUS,
        "Probe the configured Broker single-node or cluster topology for live reachability.",
        False,
        _broker_tool,
    ),
)

MCP_TOOL_NAMES: tuple[str, ...] = tuple(name.value for name, _desc, _ws, _run in _TOOLS)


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
            input_schema=_workspace_schema() if takes_workspace else _empty_schema(),
        )
        for name, description, takes_workspace, _run in _TOOLS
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
) -> McpToolCallResult:
    """Execute one Heterarchy MCP tool.

    Args:
        name: Existing tool name.
        arguments: Tool arguments.
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias for loopback TCP probes.
    Return:
        McpToolCallResult; tool failures are reported with isError instead of raising.
    """
    runner = next(run for tool, _desc, _ws, run in _TOOLS if tool.value == name)
    try:
        if runner is _broker_tool:
            text = await _broker_tool(
                arguments,
                session,
                orchestration_calling,
                broker_probe_loopback_host=broker_probe_loopback_host,
            )
        else:
            text = await runner(arguments, session, orchestration_calling)
    except Exception:
        _LOGGER.warning("MCP tool '%s' execution failed", name, exc_info=True)
        failed = McpToolCallResult(
            content=[McpTextContent(type="text", text=f"{name} failed due to an internal error")],
            is_error=True,
        )
        return failed
    result = McpToolCallResult(content=[McpTextContent(type="text", text=text)], is_error=False)
    return result
