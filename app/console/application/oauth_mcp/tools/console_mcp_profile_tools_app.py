"""Streamable HTTP MCP tools for listing, creating, and updating global Agent Profiles."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.application.oauth_mcp.tools.console_mcp_tool_arg_helpers import (
    build_optional_execution_preference,
    optional_bounded_int_argument,
    optional_canonical_uuid_argument,
    optional_str_argument,
    optional_str_list_argument,
    optional_trimmed_str_argument,
    required_non_empty_str_argument,
    required_positive_int_argument,
    resolved_uuid_argument,
    slugify_profile_stable_name,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpAgentProfilesPage,
    McpToolArrayPropertySchema,
    McpToolInputSchema,
    McpToolPropertySchema,
    McpToolScalarArrayItemSchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.schema.profile.orchestration_profile_schema import (
    CreateProfileRequest,
    ProfileCreateResponse,
    ProfileListResponse,
    ProfileMutationResponse,
    UpdateProfileConfigRequest,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import ProfileListFilter
from app.shared.types.base_types import JsonObject, JsonValue

LIST_AGENT_PROFILES_DESCRIPTION = (
    "List one page of global Agent Profiles (up to limit 1..=64, default 64) including profileId, "
    "displayName, stableName, preferredModel, preferredReasoning, personaSkillId, "
    "baseCapabilities, lifecycleState, revision, and executionPreference. When nextAfter is not "
    "null, pass it as after to read the next page. An empty page after a cursor can mean the "
    "cursor profile was deleted, so start the listing again. Read-only."
)
CREATE_AGENT_PROFILE_DESCRIPTION = (
    "Create (or idempotently replay by request_id) a global Agent Profile with optional "
    "preferred_model, preferred_reasoning, persona_skill_id (e.g. 'persona-quant-ceo'), "
    "base_capabilities, and cli_engine ('claude' | 'agy' | 'codex') execution preference."
)
UPDATE_AGENT_PROFILE_DESCRIPTION = (
    "Replace mutable configuration (display_name, preferred_model, preferred_reasoning, "
    "persona_skill_id, base_capabilities, optional cli_engine) of an existing Agent Profile "
    "fenced to expected_revision."
)

_BASE_CAPABILITIES_PROPERTY = McpToolArrayPropertySchema(
    type="array",
    description="Optional reusable capability labels (array of strings).",
    items=McpToolScalarArrayItemSchema(type="string"),
)
_PREFERRED_MODEL_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Optional preferred active model identifier (e.g. 'gemini-4-hydrogen', 'gpt-6-luna').",
)
_PREFERRED_REASONING_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Optional preferred reasoning effort (e.g. 'high', 'xhigh', 'max', 'extra').",
)
_PERSONA_SKILL_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description=(
        "Optional bound Mission Persona skill ID matching ^[a-z0-9][a-z0-9-]{0,63}$ "
        "(e.g. 'persona-quant-ceo'); blank or null clears the binding."
    ),
)
_CLI_ENGINE_PROPERTY = McpToolPropertySchema(
    type="string",
    description=(
        "Optional CLI engine ('claude', 'agy', or 'codex'). When set alongside preferred_model, "
        "populates executionPreference."
    ),
)
_REQUEST_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Optional canonical non-nil lowercase UUID for idempotency (auto-generated if omitted).",
)


def list_agent_profiles_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_list_agent_profiles.

    Return:
        McpToolInputSchema accepting an optional limit integer (1..=64) and an after cursor.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "limit": McpToolPropertySchema(
                type="integer",
                description="Maximum number of Agent Profiles to return (1..=64, default 64).",
            ),
            "after": McpToolPropertySchema(
                type="string",
                description="Optional nextAfter UUID of the previous page (canonical lowercase).",
            ),
        },
        required=[],
        additional_properties=False,
    )
    return result


def create_agent_profile_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_create_agent_profile.

    Return:
        McpToolInputSchema for global Agent Profile creation.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "display_name": McpToolPropertySchema(
                type="string",
                description="Human-readable Agent Profile display name (required).",
            ),
            "stable_name": McpToolPropertySchema(
                type="string",
                description="Optional stable Profile slug (slugified from display_name if omitted).",
            ),
            "preferred_model": _PREFERRED_MODEL_PROPERTY,
            "preferred_reasoning": _PREFERRED_REASONING_PROPERTY,
            "persona_skill_id": _PERSONA_SKILL_ID_PROPERTY,
            "base_capabilities": _BASE_CAPABILITIES_PROPERTY,
            "cli_engine": _CLI_ENGINE_PROPERTY,
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["display_name"],
        additional_properties=False,
    )
    return result


def update_agent_profile_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_update_agent_profile.

    Return:
        McpToolInputSchema for revision-fenced Agent Profile configuration updates.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "profile_id": McpToolPropertySchema(
                type="string",
                description="Target global Agent Profile UUID (canonical lowercase hyphenated).",
            ),
            "expected_revision": McpToolPropertySchema(
                type="integer",
                description="Expected current Agent Profile revision (>= 1).",
            ),
            "display_name": McpToolPropertySchema(
                type="string",
                description="Updated Agent Profile display name (required).",
            ),
            "preferred_model": _PREFERRED_MODEL_PROPERTY,
            "preferred_reasoning": _PREFERRED_REASONING_PROPERTY,
            "persona_skill_id": _PERSONA_SKILL_ID_PROPERTY,
            "base_capabilities": _BASE_CAPABILITIES_PROPERTY,
            "cli_engine": _CLI_ENGINE_PROPERTY,
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["profile_id", "expected_revision", "display_name"],
        additional_properties=False,
    )
    return result


async def list_agent_profiles_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """List one page of global Agent Profiles from Orchestration.

    Args:
        arguments: Tool arguments optionally carrying limit (1..=64) and after.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the page and, when the page is full, the cursor of the next one.
    """
    limit = optional_bounded_int_argument(
        arguments=arguments,
        name="limit",
        minimum=1,
        maximum=64,
        default=64,
    )
    outcome = await ProfileApplication(orchestration_calling=orchestration_calling).fetch_profiles(
        filters=ProfileListFilter(
            limit=limit,
            after=optional_canonical_uuid_argument(arguments=arguments, name="after"),
        )
    )
    raise_on_orchestration_rejection(outcome=outcome)
    profiles = ProfileListResponse.model_validate(outcome.response).root
    result = render_mcp_json(
        model=McpAgentProfilesPage(
            profiles=profiles,
            nextAfter=profiles[-1].profile_id if len(profiles) == limit else None,
        )
    )
    return result


async def create_agent_profile_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Create or idempotently replay one global Agent Profile through ProfileApplication.

    Args:
        arguments: Tool arguments carrying display_name and optional configuration fields.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of ProfileCreateResponse.
    """
    display_name = required_non_empty_str_argument(arguments=arguments, name="display_name")
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    stable_name = optional_trimmed_str_argument(
        arguments=arguments, name="stable_name"
    ) or slugify_profile_stable_name(
        display_name=display_name,
        fallback_request_id=request_id,
    )
    preferred_model = optional_trimmed_str_argument(arguments=arguments, name="preferred_model")
    preferred_reasoning = optional_trimmed_str_argument(
        arguments=arguments, name="preferred_reasoning"
    )
    persona_skill_id = optional_str_argument(arguments=arguments, name="persona_skill_id")
    base_capabilities = optional_str_list_argument(arguments=arguments, name="base_capabilities")
    execution_preference = build_optional_execution_preference(
        arguments=arguments,
        preferred_model=preferred_model,
        preferred_reasoning=preferred_reasoning,
        base_capabilities=base_capabilities,
    )
    capabilities_wire: list[JsonValue] = list(base_capabilities)
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "stableName": stable_name,
        "displayName": display_name,
        "preferredModel": preferred_model,
        "preferredReasoning": preferred_reasoning,
        "personaSkillId": persona_skill_id,
        "baseCapabilities": capabilities_wire,
        "executionPreference": execution_preference,
    }
    request = CreateProfileRequest.model_validate(wire_payload)
    outcome = await ProfileApplication(orchestration_calling=orchestration_calling).create_profile(
        request=request
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=ProfileCreateResponse.model_validate(outcome.response))
    return result


async def update_agent_profile_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Update mutable configuration of an existing Agent Profile at an expected revision.

    Args:
        arguments: Tool arguments carrying profile_id, expected_revision, and display_name.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of ProfileMutationResponse.
    """
    profile_id = canonical_uuid_argument(arguments=arguments, name="profile_id")
    expected_revision = required_positive_int_argument(
        arguments=arguments, name="expected_revision"
    )
    display_name = required_non_empty_str_argument(arguments=arguments, name="display_name")
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    preferred_model = optional_trimmed_str_argument(arguments=arguments, name="preferred_model")
    preferred_reasoning = optional_trimmed_str_argument(
        arguments=arguments, name="preferred_reasoning"
    )
    persona_skill_id = optional_str_argument(arguments=arguments, name="persona_skill_id")
    base_capabilities = optional_str_list_argument(arguments=arguments, name="base_capabilities")
    execution_preference = build_optional_execution_preference(
        arguments=arguments,
        preferred_model=preferred_model,
        preferred_reasoning=preferred_reasoning,
        base_capabilities=base_capabilities,
    )
    capabilities_wire: list[JsonValue] = list(base_capabilities)
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "expectedRevision": expected_revision,
        "displayName": display_name,
        "preferredModel": preferred_model,
        "preferredReasoning": preferred_reasoning,
        "personaSkillId": persona_skill_id,
        "baseCapabilities": capabilities_wire,
        "executionPreference": execution_preference,
    }
    request = UpdateProfileConfigRequest.model_validate(wire_payload)
    outcome = await ProfileApplication(
        orchestration_calling=orchestration_calling
    ).update_profile_config(profile_id=profile_id, request=request)
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=ProfileMutationResponse.model_validate(outcome.response))
    return result
