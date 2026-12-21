"""Streamable HTTP MCP tools for emergency-stopping an Organization Team or entire Organization."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.application.oauth_mcp.console_mcp_schedule_helpers_app import optional_mcp_bool
from app.console.application.organization.console_org_control_app import (
    stop_organization,
    stop_organization_team,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

STOP_ORGANIZATION_TEAM_DESCRIPTION = (
    "Abort all open DAG runs belonging to one Organization Team and optionally pause schedules "
    "bound to that team."
)
STOP_ORGANIZATION_DESCRIPTION = (
    "Emergency-stop all open DAG runs across an entire Organization and optionally pause all "
    "enabled schedules belonging to the Organization or its teams."
)


def stop_organization_team_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_stop_organization_team.

    Args:
        None.
    Return:
        McpToolInputSchema accepting organization_id, team_id, and optional pause_schedules.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "organization_id": McpToolPropertySchema(
                type="string",
                description="Native Organization UUID (canonical lowercase hyphenated).",
            ),
            "team_id": McpToolPropertySchema(
                type="string",
                description="Organization Team UUID (canonical lowercase hyphenated).",
            ),
            "pause_schedules": McpToolPropertySchema(
                type="boolean",
                description="When true, disable enabled schedules bound to this team (default false).",
            ),
        },
        required=["organization_id", "team_id"],
        additional_properties=False,
    )


def stop_organization_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_stop_organization.

    Args:
        None.
    Return:
        McpToolInputSchema accepting organization_id and optional pause_schedules.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "organization_id": McpToolPropertySchema(
                type="string",
                description="Native Organization UUID (canonical lowercase hyphenated).",
            ),
            "pause_schedules": McpToolPropertySchema(
                type="boolean",
                description="When true, disable enabled schedules for this Organization (default true).",
            ),
        },
        required=["organization_id"],
        additional_properties=False,
    )


async def stop_organization_team_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Abort open DAG runs of one Organization Team and optionally pause its schedules via MCP.

    Args:
        arguments: Tool arguments carrying organization_id, team_id, and optional pause_schedules.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of StopOrganizationTeamResponse.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    pause_schedules = optional_mcp_bool(arguments=arguments, key="pause_schedules", default=False)
    response = await stop_organization_team(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        team_id=team_id,
        pause_schedules=pause_schedules,
    )
    return render_mcp_json(model=response)


async def stop_organization_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Abort all open DAG runs across an Organization and optionally pause its schedules via MCP.

    Args:
        arguments: Tool arguments carrying organization_id and optional pause_schedules.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of StopOrganizationResponse.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    pause_schedules = optional_mcp_bool(arguments=arguments, key="pause_schedules", default=True)
    response = await stop_organization(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        pause_schedules=pause_schedules,
    )
    return render_mcp_json(model=response)
