"""Registry entries for installed-skill, Agent Profile, and Native Organization MCP tools."""

from app.console.application.oauth_mcp.tools.console_mcp_organization_mutation_tools_app import (
    ADD_ORGANIZATION_TEAM_MEMBER_DESCRIPTION,
    CREATE_ORGANIZATION_DESCRIPTION,
    CREATE_ORGANIZATION_TEAM_DESCRIPTION,
    add_organization_team_member_input_schema,
    add_organization_team_member_mcp_tool,
    create_organization_input_schema,
    create_organization_team_input_schema,
    create_organization_team_mcp_tool,
)
from app.console.application.oauth_mcp.tools.console_mcp_profile_tools_app import (
    CREATE_AGENT_PROFILE_DESCRIPTION,
    LIST_AGENT_PROFILES_DESCRIPTION,
    UPDATE_AGENT_PROFILE_DESCRIPTION,
    create_agent_profile_input_schema,
    create_agent_profile_mcp_tool,
    list_agent_profiles_input_schema,
    list_agent_profiles_mcp_tool,
    update_agent_profile_input_schema,
    update_agent_profile_mcp_tool,
)
from app.console.application.oauth_mcp.tools.console_mcp_skill_tools_app import (
    LIST_INSTALLED_SKILLS_DESCRIPTION,
    list_installed_skills_input_schema,
    list_installed_skills_mcp_tool,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import McpToolInputSchema
from app.console.schema.types.console_oauth_mcp_types import ToolRunner
from app.shared.ingredient_element.gateway.oauth_mcp_enums import HeterarchyMcpToolNameEnum

PERSONA_ORG_TOOL_SCHEMAS: dict[HeterarchyMcpToolNameEnum, McpToolInputSchema] = {
    HeterarchyMcpToolNameEnum.LIST_INSTALLED_SKILLS: list_installed_skills_input_schema(),
    HeterarchyMcpToolNameEnum.LIST_AGENT_PROFILES: list_agent_profiles_input_schema(),
    HeterarchyMcpToolNameEnum.CREATE_AGENT_PROFILE: create_agent_profile_input_schema(),
    HeterarchyMcpToolNameEnum.UPDATE_AGENT_PROFILE: update_agent_profile_input_schema(),
    HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION: create_organization_input_schema(),
    HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION_TEAM: create_organization_team_input_schema(),
    HeterarchyMcpToolNameEnum.ADD_ORGANIZATION_TEAM_MEMBER: (
        add_organization_team_member_input_schema()
    ),
}

PERSONA_ORG_TOOLS: tuple[tuple[HeterarchyMcpToolNameEnum, str, ToolRunner | None], ...] = (
    (
        HeterarchyMcpToolNameEnum.LIST_INSTALLED_SKILLS,
        LIST_INSTALLED_SKILLS_DESCRIPTION,
        list_installed_skills_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_AGENT_PROFILES,
        LIST_AGENT_PROFILES_DESCRIPTION,
        list_agent_profiles_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.CREATE_AGENT_PROFILE,
        CREATE_AGENT_PROFILE_DESCRIPTION,
        create_agent_profile_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.UPDATE_AGENT_PROFILE,
        UPDATE_AGENT_PROFILE_DESCRIPTION,
        update_agent_profile_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION,
        CREATE_ORGANIZATION_DESCRIPTION,
        None,
    ),
    (
        HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION_TEAM,
        CREATE_ORGANIZATION_TEAM_DESCRIPTION,
        create_organization_team_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.ADD_ORGANIZATION_TEAM_MEMBER,
        ADD_ORGANIZATION_TEAM_MEMBER_DESCRIPTION,
        add_organization_team_member_mcp_tool,
    ),
)
