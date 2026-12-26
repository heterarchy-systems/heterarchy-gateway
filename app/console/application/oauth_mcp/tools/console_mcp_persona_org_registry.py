"""Registry entries for installed-skill, Agent Profile, and Native Organization MCP tools."""

from app.console.application.oauth_mcp.tools.console_mcp_organization_control_tools_app import (
    STOP_ORGANIZATION_DESCRIPTION,
    STOP_ORGANIZATION_TEAM_DESCRIPTION,
    stop_organization_input_schema,
    stop_organization_mcp_tool,
    stop_organization_team_input_schema,
    stop_organization_team_mcp_tool,
)
from app.console.application.oauth_mcp.tools.console_mcp_organization_mutation_tools_app import (
    ADD_ORGANIZATION_TEAM_MEMBER_DESCRIPTION,
    CREATE_ORGANIZATION_DESCRIPTION,
    CREATE_ORGANIZATION_TEAM_DESCRIPTION,
    DELETE_ORGANIZATION_DESCRIPTION,
    DELETE_ORGANIZATION_TEAM_DESCRIPTION,
    add_organization_team_member_input_schema,
    add_organization_team_member_mcp_tool,
    create_organization_input_schema,
    create_organization_team_input_schema,
    create_organization_team_mcp_tool,
    delete_organization_input_schema,
    delete_organization_mcp_tool,
    delete_organization_team_input_schema,
    delete_organization_team_mcp_tool,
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
from app.console.application.oauth_mcp.tools.console_mcp_team_preset_tools_app import (
    APPLY_TEAM_PRESET_DESCRIPTION,
    DELETE_TEAM_PRESET_DESCRIPTION,
    LIST_TEAM_PRESETS_DESCRIPTION,
    SAVE_TEAM_PRESET_DESCRIPTION,
    apply_team_preset_input_schema,
    apply_team_preset_mcp_tool,
    delete_team_preset_input_schema,
    delete_team_preset_mcp_tool,
    list_team_presets_input_schema,
    list_team_presets_mcp_tool,
    save_team_preset_input_schema,
    save_team_preset_mcp_tool,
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
    HeterarchyMcpToolNameEnum.DELETE_ORGANIZATION: delete_organization_input_schema(),
    HeterarchyMcpToolNameEnum.CREATE_ORGANIZATION_TEAM: create_organization_team_input_schema(),
    HeterarchyMcpToolNameEnum.ADD_ORGANIZATION_TEAM_MEMBER: (
        add_organization_team_member_input_schema()
    ),
    HeterarchyMcpToolNameEnum.DELETE_ORGANIZATION_TEAM: delete_organization_team_input_schema(),
    HeterarchyMcpToolNameEnum.STOP_ORGANIZATION_TEAM: stop_organization_team_input_schema(),
    HeterarchyMcpToolNameEnum.STOP_ORGANIZATION: stop_organization_input_schema(),
    HeterarchyMcpToolNameEnum.LIST_TEAM_PRESETS: list_team_presets_input_schema(),
    HeterarchyMcpToolNameEnum.SAVE_TEAM_PRESET: save_team_preset_input_schema(),
    HeterarchyMcpToolNameEnum.DELETE_TEAM_PRESET: delete_team_preset_input_schema(),
    HeterarchyMcpToolNameEnum.APPLY_TEAM_PRESET: apply_team_preset_input_schema(),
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
        HeterarchyMcpToolNameEnum.DELETE_ORGANIZATION,
        DELETE_ORGANIZATION_DESCRIPTION,
        delete_organization_mcp_tool,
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
    (
        HeterarchyMcpToolNameEnum.DELETE_ORGANIZATION_TEAM,
        DELETE_ORGANIZATION_TEAM_DESCRIPTION,
        delete_organization_team_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.STOP_ORGANIZATION_TEAM,
        STOP_ORGANIZATION_TEAM_DESCRIPTION,
        stop_organization_team_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.STOP_ORGANIZATION,
        STOP_ORGANIZATION_DESCRIPTION,
        stop_organization_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_TEAM_PRESETS,
        LIST_TEAM_PRESETS_DESCRIPTION,
        list_team_presets_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.SAVE_TEAM_PRESET,
        SAVE_TEAM_PRESET_DESCRIPTION,
        save_team_preset_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.DELETE_TEAM_PRESET,
        DELETE_TEAM_PRESET_DESCRIPTION,
        delete_team_preset_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.APPLY_TEAM_PRESET,
        APPLY_TEAM_PRESET_DESCRIPTION,
        apply_team_preset_mcp_tool,
    ),
)
