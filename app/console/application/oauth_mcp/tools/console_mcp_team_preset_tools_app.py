"""Streamable HTTP MCP tools for listing, saving, deleting, and deploying Team Profile Presets."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import render_mcp_json
from app.console.application.oauth_mcp.tools.console_mcp_tool_arg_helpers import (
    optional_bool_argument,
    optional_str_argument,
    required_non_empty_str_argument,
)
from app.console.application.organization.console_team_preset_app import (
    apply_team_preset,
    delete_team_preset_and_list,
    list_team_presets_response,
    upsert_team_preset_from_request,
)
from app.console.schema.hub.console_team_preset_schema import (
    ApplyTeamPresetRequest,
    UpsertTeamPresetRequest,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolArrayPropertySchema,
    McpToolInputSchema,
    McpToolObjectArrayItemSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

LIST_TEAM_PRESETS_DESCRIPTION = (
    "List declarative Team Profile Presets saved in Console PostgreSQL (preset_id, display_name, "
    "description, and 2..=8 member specs with engine/model/reasoning_effort/persona_skill_id). Read-only."
)
SAVE_TEAM_PRESET_DESCRIPTION = (
    "Save or update a reusable Team Profile Preset with 2..=8 declarative member seat specs "
    "(display_name, role_label, cli_engine, model_id, reasoning_effort, optional persona_skill_id, "
    "optional base_capabilities) so teams can be deployed in 1 click even after organization resets."
)
DELETE_TEAM_PRESET_DESCRIPTION = (
    "Delete a saved Team Profile Preset by preset_id and return the remaining preset inventory."
)
APPLY_TEAM_PRESET_DESCRIPTION = (
    "Deploy a saved Team Profile Preset into an ACTIVE Native Organization: reuses matching idle "
    "Agent Profiles (when reuse_idle_profiles=true), provisions any missing Agent Profiles, and "
    "forms the Organization Team in one atomic workflow."
)


def list_team_presets_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_list_team_presets.

    Args:
        None.
    Return:
        Zero-argument McpToolInputSchema.
    """
    return McpToolInputSchema(
        type="object",
        properties={},
        required=[],
        additional_properties=False,
    )


def save_team_preset_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_save_team_preset.

    Args:
        None.
    Return:
        McpToolInputSchema accepting preset_id, display_name, description, and members.
    """
    member_item_schema = McpToolObjectArrayItemSchema(
        type="object",
        properties={
            "display_name": McpToolPropertySchema(
                type="string",
                description="Agent Profile display name for this team seat.",
            ),
            "role_label": McpToolPropertySchema(
                type="string",
                description="Single-line role label inside the Team (1..=64 chars).",
            ),
            "cli_engine": McpToolPropertySchema(
                type="string",
                description="CLI engine ('claude', 'agy', or 'codex').",
            ),
            "model_id": McpToolPropertySchema(
                type="string",
                description="Active model identifier (e.g. 'gemini-4-neon', 'claude-sonnet-5-5').",
            ),
            "reasoning_effort": McpToolPropertySchema(
                type="string",
                description="Configured effect / reasoning effort (e.g. 'low', 'medium', 'high', 'extra').",
            ),
            "persona_skill_id": McpToolPropertySchema(
                type="string",
                description="Optional Mission Persona skill ID (e.g. 'persona-geopolitics-analyst').",
            ),
        },
        required=["display_name", "role_label", "cli_engine", "model_id", "reasoning_effort"],
        additional_properties=True,
    )
    return McpToolInputSchema(
        type="object",
        properties={
            "preset_id": McpToolPropertySchema(
                type="string",
                description="Preset slug identifier (lowercase letters, digits, hyphens, underscores).",
            ),
            "display_name": McpToolPropertySchema(
                type="string",
                description="Default Team name and preset title.",
            ),
            "description": McpToolPropertySchema(
                type="string",
                description="Team purpose / charter text.",
            ),
            "members": McpToolArrayPropertySchema(
                type="array",
                description="Ordered Team member seat specs (2..=8 members).",
                items=member_item_schema,
            ),
        },
        required=["preset_id", "display_name", "members"],
        additional_properties=False,
    )


def delete_team_preset_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_delete_team_preset.

    Args:
        None.
    Return:
        McpToolInputSchema requiring preset_id.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "preset_id": McpToolPropertySchema(
                type="string",
                description="Saved Team Preset slug identifier to delete.",
            ),
        },
        required=["preset_id"],
        additional_properties=False,
    )


def apply_team_preset_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_apply_team_preset.

    Args:
        None.
    Return:
        McpToolInputSchema requiring preset_id and organization_id.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "preset_id": McpToolPropertySchema(
                type="string",
                description="Saved Team Preset slug identifier to deploy.",
            ),
            "organization_id": McpToolPropertySchema(
                type="string",
                description="Target ACTIVE Native Organization UUID.",
            ),
            "team_name": McpToolPropertySchema(
                type="string",
                description="Optional Team name override (defaults to preset display_name).",
            ),
            "purpose": McpToolPropertySchema(
                type="string",
                description="Optional Team purpose override (defaults to preset description).",
            ),
            "reuse_idle_profiles": McpToolPropertySchema(
                type="boolean",
                description="Reuse unassigned matching active Agent Profiles when available (default true).",
            ),
        },
        required=["preset_id", "organization_id"],
        additional_properties=False,
    )


async def list_team_presets_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """List all saved Team Profile Presets.

    Args:
        arguments: Empty tool arguments object.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text of TeamPresetsResponse.
    """
    if arguments:
        unknown = ", ".join(sorted(arguments))
        raise ValueError(f"heterarchy_list_team_presets accepts no arguments (got: {unknown})")
    response = await list_team_presets_response(session=session)
    return render_mcp_json(model=response)


async def save_team_preset_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """Create or update a declarative Team Profile Preset.

    Args:
        arguments: Tool arguments validated against UpsertTeamPresetRequest.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text of refreshed TeamPresetsResponse.
    """
    payload = UpsertTeamPresetRequest.model_validate(dict(arguments))
    response = await upsert_team_preset_from_request(session=session, payload=payload)
    return render_mcp_json(model=response)


async def delete_team_preset_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """Delete a Team Profile Preset by preset_id.

    Args:
        arguments: Tool arguments carrying preset_id.
        session: Open async console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text of refreshed TeamPresetsResponse.
    """
    preset_id = required_non_empty_str_argument(arguments=arguments, name="preset_id")
    response = await delete_team_preset_and_list(session=session, preset_id=preset_id)
    return render_mcp_json(model=response)


async def apply_team_preset_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Deploy a saved Team Profile Preset into an active Native Organization.

    Args:
        arguments: Tool arguments carrying preset_id, organization_id, and optional overrides.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of ApplyTeamPresetResponse.
    """
    preset_id = required_non_empty_str_argument(arguments=arguments, name="preset_id")
    organization_id = required_non_empty_str_argument(arguments=arguments, name="organization_id")
    team_name = optional_str_argument(arguments=arguments, name="team_name")
    purpose = optional_str_argument(arguments=arguments, name="purpose")
    reuse_idle = optional_bool_argument(
        arguments=arguments, name="reuse_idle_profiles", default=True
    )
    request = ApplyTeamPresetRequest(
        organization_id=organization_id,
        team_name=team_name,
        purpose=purpose,
        reuse_idle_profiles=reuse_idle,
    )
    response = await apply_team_preset(
        session=session,
        preset_id=preset_id,
        payload=request,
        orchestration_calling=orchestration_calling,
    )
    return render_mcp_json(model=response)
