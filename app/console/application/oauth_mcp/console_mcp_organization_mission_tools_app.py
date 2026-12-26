"""Read-only native Organization Team Mission MCP tools backed by Orchestration."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.orchestration.application.organization.organization_mission_app import (
    OrganizationMissionApplication,
)
from app.orchestration.schema.organization.orchestration_organization_mission_schema import (
    OrganizationMissionListResponse,
    OrganizationMissionReadResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

LIST_TEAM_MISSIONS_DESCRIPTION = (
    "List the newest Missions (up to 32) of one native Organization Team, together with the "
    "Team's current leadership (state, leader, revision and basis, e.g. MERIT_SELECTED). Each "
    "row shows the Mission state and close reason, its evaluation plan state, the latest "
    "disposition kind and the merit outcome (SELECTED, LEADERLESS or HOLD). Read-only."
)
GET_TEAM_MISSION_DESCRIPTION = (
    "Read one native Organization Team Mission in full: the evaluation plan with its T0 "
    "publish time, T1 submission cutoff and T2 checkpoint; every pre-declared obligation with "
    "its assignee, exact integer weight, acceptance criteria, submissions (late after T1) and "
    "verdict status (PENDING until an independent verifier records ACCEPTED or "
    "CONFIRMED_UNFULFILLED); the leadership candidates with their responses and evidence; the "
    "per-member performance ledger as exact accepted/obligation/pending weights (no rounded "
    "ratio); and every disposition with the leader-selection outcome, hold or leaderless "
    "reason, tied candidates and the member snapshots it was decided on. Read-only."
)

_ORGANIZATION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Native Organization UUID (canonical lowercase hyphenated).",
)
_TEAM_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Organization Team UUID (canonical lowercase hyphenated).",
)
_MISSION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Mission UUID (canonical lowercase hyphenated).",
)


def list_team_missions_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_list_team_missions.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id and team_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
        },
        required=["organization_id", "team_id"],
        additional_properties=False,
    )
    return result


def team_mission_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_get_team_mission.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id, team_id and mission_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
            "mission_id": _MISSION_ID_PROPERTY,
        },
        required=["organization_id", "team_id", "mission_id"],
        additional_properties=False,
    )
    return result


async def list_team_missions_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """List one Team's newest Missions exactly as Orchestration returns them.

    Args:
        arguments: Tool arguments carrying organization_id and team_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the Team Mission list response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    outcome = await OrganizationMissionApplication(calling=orchestration_calling).list_missions(
        organization_id=organization_id,
        team_id=team_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationMissionListResponse.model_validate(outcome.response))
    return result


async def team_mission_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Read one Team Mission exactly as Orchestration returns it.

    Args:
        arguments: Tool arguments carrying organization_id, team_id and mission_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the Mission read response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    mission_id = canonical_uuid_argument(arguments=arguments, name="mission_id")
    outcome = await OrganizationMissionApplication(calling=orchestration_calling).fetch_mission(
        organization_id=organization_id,
        team_id=team_id,
        mission_id=mission_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationMissionReadResponse.model_validate(outcome.response))
    return result
