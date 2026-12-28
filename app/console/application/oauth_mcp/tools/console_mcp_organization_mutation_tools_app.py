"""Streamable HTTP MCP tools for creating Native Organizations, Teams, and Team Members."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_project_organization_app import (
    create_project_organization,
)
from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.application.oauth_mcp.tools.console_mcp_tool_arg_helpers import (
    optional_bounded_int_argument,
    optional_str_argument,
    required_non_empty_str_argument,
    required_positive_int_argument,
    required_str_argument,
    resolved_uuid_argument,
)
from app.console.application.organization.console_org_control_app import (
    cascade_delete_organization_team,
)
from app.console.application.organization.console_org_delete_app import (
    hard_delete_organization,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolArrayPropertySchema,
    McpToolInputSchema,
    McpToolObjectArrayItemSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
    OrganizationTeamCreateRequest,
    OrganizationTeamDeleteRequest,
    OrganizationTeamMemberAddRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationCreateResponse,
    OrganizationTeamAlreadyDeletedResponse,
    OrganizationTeamMutationResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import OrganizationLimitEnum
from app.shared.types.base_types import JsonObject, JsonValue

CREATE_ORGANIZATION_DESCRIPTION = (
    "Provision a Console project's workspace scope and create (or idempotently replay) its "
    "Native Organization bound to an existing global Orchestrator Agent Profile."
)
DELETE_ORGANIZATION_DESCRIPTION = (
    "Authoritatively hard-delete a Native Organization, its Teams, bound DAG runs, collab "
    "sessions, schedules, and CEO chat history while strictly preserving global Agent Profiles, "
    "Presets, Skill Packages, and Folders."
)
CREATE_ORGANIZATION_TEAM_DESCRIPTION = (
    "Form (or idempotently replay) a Native Organization Team from existing global Agent "
    "Profiles with optional per-member role labels and persona_skill_id overrides."
)
ADD_ORGANIZATION_TEAM_MEMBER_DESCRIPTION = (
    "Add (or idempotently replay) one global Agent Profile to an existing Native Organization "
    "Team at expected_team_revision, with optional role and persona_skill_id override."
)
DELETE_ORGANIZATION_TEAM_DESCRIPTION = (
    "Delete (or idempotently replay) an idle Native Organization Team at expected_team_revision, "
    "releasing its members and freeing its Organization team-cap slot."
)

_ALLOWED_MEMBER_KEYS: tuple[str, ...] = ("profile_id", "role", "persona_skill_id")
_ORGANIZATION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Native Organization UUID (canonical lowercase hyphenated).",
)
_TEAM_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Organization Team UUID (canonical lowercase hyphenated).",
)
_PROFILE_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Existing global Agent Profile UUID (canonical lowercase hyphenated).",
)
_ROLE_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Optional single-line role label inside the Team (1..=64 chars).",
)
_PERSONA_SKILL_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description=(
        "Optional per-member Mission Persona skill ID override matching "
        "^[a-z0-9][a-z0-9-]{0,63}$ (inherits Profile personaSkillId when omitted/null)."
    ),
)
_REQUEST_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Optional canonical non-nil lowercase UUID for idempotency (auto-generated if omitted).",
)


def create_organization_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_create_organization.

    Return:
        McpToolInputSchema for project-backed Native Organization creation.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "project_id": McpToolPropertySchema(
                type="string",
                description="Existing Console project identifier whose workspace owns this Organization.",
            ),
            "display_name": McpToolPropertySchema(
                type="string",
                description="Single-line Organization display name (1..=128 chars).",
            ),
            "purpose": McpToolPropertySchema(
                type="string",
                description="Organization purpose text (0..=2048 chars).",
            ),
            "orchestrator_profile_id": McpToolPropertySchema(
                type="string",
                description="Existing global Agent Profile UUID serving as the Organization Orchestrator.",
            ),
            "organization_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional caller-chosen canonical non-nil lowercase Organization UUID "
                    "(auto-generated if omitted)."
                ),
            ),
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["project_id", "display_name", "purpose", "orchestrator_profile_id"],
        additional_properties=False,
    )
    return result


def create_organization_team_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_create_organization_team.

    Return:
        McpToolInputSchema for Native Organization Team creation.
    """
    member_item_schema = McpToolObjectArrayItemSchema(
        type="object",
        properties={
            "profile_id": _PROFILE_ID_PROPERTY,
            "role": _ROLE_PROPERTY,
            "persona_skill_id": _PERSONA_SKILL_ID_PROPERTY,
        },
        required=["profile_id"],
        additional_properties=False,
    )
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "name": McpToolPropertySchema(
                type="string",
                description="Non-blank durable Team name.",
            ),
            "purpose": McpToolPropertySchema(
                type="string",
                description="Team purpose text.",
            ),
            "max_members": McpToolPropertySchema(
                type="integer",
                description="Optional Team member cap (2..=8, default max(2, len(members))).",
            ),
            "members": McpToolArrayPropertySchema(
                type="array",
                description="Initial Team member entries ({ profile_id, role?, persona_skill_id? }).",
                items=member_item_schema,
            ),
            "team_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional caller-chosen canonical non-nil lowercase Team UUID "
                    "(auto-generated if omitted)."
                ),
            ),
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["organization_id", "name", "purpose", "members"],
        additional_properties=False,
    )
    return result


def add_organization_team_member_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_add_organization_team_member.

    Return:
        McpToolInputSchema for adding one member to a Native Organization Team.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
            "expected_team_revision": McpToolPropertySchema(
                type="integer",
                description="Expected current Team revision (>= 1).",
            ),
            "profile_id": _PROFILE_ID_PROPERTY,
            "role": _ROLE_PROPERTY,
            "persona_skill_id": _PERSONA_SKILL_ID_PROPERTY,
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["organization_id", "team_id", "expected_team_revision", "profile_id"],
        additional_properties=False,
    )
    return result


def delete_organization_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_delete_organization.

    Return:
        McpToolInputSchema for authoritative Native Organization hard-deletion.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
        },
        required=["organization_id"],
        additional_properties=False,
    )
    return result


def delete_organization_team_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_delete_organization_team.

    Return:
        McpToolInputSchema for deleting a Native Organization Team.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
            "expected_team_revision": McpToolPropertySchema(
                type="integer",
                description="Expected current Team revision (>= 1).",
            ),
            "request_id": _REQUEST_ID_PROPERTY,
        },
        required=["organization_id", "team_id", "expected_team_revision"],
        additional_properties=False,
    )
    return result


def _parse_team_member_wire_item(*, raw_item: JsonValue, index: int) -> JsonObject:
    """Parse one member object from MCP tool arguments into camelCase wire keys.

    Args:
        raw_item: Unvalidated JSON element from the members array.
        index: Zero-based member position for error context.
    Return:
        CamelCase member input object ready for OrganizationTeamCreateRequest validation.
    """
    if not isinstance(raw_item, dict):
        raise ValueError(f"members[{index}] must be an object")
    unknown_keys = sorted(key for key in raw_item if key not in _ALLOWED_MEMBER_KEYS)
    if unknown_keys:
        joined = ", ".join(unknown_keys)
        raise ValueError(f"members[{index}] contains unknown fields: {joined}")
    profile_id = canonical_uuid_argument(arguments=raw_item, name="profile_id")
    role = optional_str_argument(arguments=raw_item, name="role")
    persona_skill_id = optional_str_argument(arguments=raw_item, name="persona_skill_id")
    result: JsonObject = {
        "profileId": str(profile_id),
        "role": role,
        "personaSkillId": persona_skill_id,
    }
    return result


async def create_organization_mcp_tool(
    *,
    arguments: ToolArguments,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Resolve the Console project and create its Native Organization via project-scoped service.

    Args:
        arguments: Tool arguments carrying project_id, display_name, purpose, orchestrator_profile_id.
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped project/workspace lock registry.
        forge_calling: Request-scoped Forge caller for workspace scope provisioning.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of OrganizationCreateResponse.
    """
    project_id = required_non_empty_str_argument(arguments=arguments, name="project_id")
    display_name = required_non_empty_str_argument(arguments=arguments, name="display_name")
    purpose = required_str_argument(arguments=arguments, name="purpose")
    orchestrator_profile_id = canonical_uuid_argument(
        arguments=arguments, name="orchestrator_profile_id"
    )
    organization_id = resolved_uuid_argument(arguments=arguments, name="organization_id")
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "organizationId": str(organization_id),
        "displayName": display_name,
        "purpose": purpose,
        "orchestratorProfileId": str(orchestrator_profile_id),
    }
    request = OrganizationCreateRequest.model_validate(wire_payload)
    outcome = await create_project_organization(
        database=database,
        lock_registry=lock_registry,
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
        request=request,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationCreateResponse.model_validate(outcome.response))
    return result


async def create_organization_team_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Create a Native Organization Team with optional per-member role and persona_skill_id.

    Args:
        arguments: Tool arguments carrying organization_id, name, purpose, and members.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of OrganizationTeamMutationResponse.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    name = required_non_empty_str_argument(arguments=arguments, name="name")
    purpose = required_str_argument(arguments=arguments, name="purpose")
    raw_members = arguments.get("members")
    if not isinstance(raw_members, list):
        raise ValueError("members must be an array of member objects")
    members_wire: list[JsonValue] = [
        _parse_team_member_wire_item(raw_item=item, index=idx)
        for idx, item in enumerate(raw_members)
    ]
    min_members = int(OrganizationLimitEnum.MIN_TEAM_MEMBERS)
    max_members_cap = int(OrganizationLimitEnum.MAX_TEAM_MEMBERS)
    max_members = optional_bounded_int_argument(
        arguments=arguments,
        name="max_members",
        minimum=min_members,
        maximum=max_members_cap,
        default=max(min_members, len(members_wire)),
    )
    team_id = resolved_uuid_argument(arguments=arguments, name="team_id")
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "teamId": str(team_id),
        "name": name,
        "purpose": purpose,
        "maxMembers": max_members,
        "members": members_wire,
    }
    request = OrganizationTeamCreateRequest.model_validate(wire_payload)
    outcome = await OrganizationNativeApplication(calling=orchestration_calling).create_team(
        organization_id=organization_id,
        request=request,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(
        model=OrganizationTeamMutationResponse.model_validate(outcome.response)
    )
    return result


async def add_organization_team_member_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Add one global Agent Profile to an existing Native Organization Team revision.

    Args:
        arguments: Tool arguments carrying organization_id, team_id, expected_team_revision, profile_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of OrganizationTeamMutationResponse.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    expected_team_revision = required_positive_int_argument(
        arguments=arguments, name="expected_team_revision"
    )
    profile_id = canonical_uuid_argument(arguments=arguments, name="profile_id")
    role = optional_str_argument(arguments=arguments, name="role")
    persona_skill_id = optional_str_argument(arguments=arguments, name="persona_skill_id")
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "expectedTeamRevision": expected_team_revision,
        "profileId": str(profile_id),
        "role": role,
        "personaSkillId": persona_skill_id,
    }
    request = OrganizationTeamMemberAddRequest.model_validate(wire_payload)
    outcome = await OrganizationNativeApplication(calling=orchestration_calling).add_team_member(
        organization_id=organization_id,
        team_id=team_id,
        request=request,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(
        model=OrganizationTeamMutationResponse.model_validate(outcome.response)
    )
    return result


async def delete_organization_team_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Abort open team DAGs, delete the Organization Team revision, and cascade-clean artifacts.

    Args:
        arguments: Tool arguments carrying organization_id, team_id, expected_team_revision.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of OrganizationTeamMutationResponse, or of
        OrganizationTeamAlreadyDeletedResponse when the Team was already gone.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    expected_team_revision = required_positive_int_argument(
        arguments=arguments, name="expected_team_revision"
    )
    request_id = resolved_uuid_argument(arguments=arguments, name="request_id")
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "expectedTeamRevision": expected_team_revision,
    }
    request = OrganizationTeamDeleteRequest.model_validate(wire_payload)
    outcome = await cascade_delete_organization_team(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        team_id=team_id,
        request=request,
    )
    if outcome is None:
        return render_mcp_json(
            model=OrganizationTeamAlreadyDeletedResponse(
                organizationId=organization_id, teamId=team_id, deleted=True
            )
        )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(
        model=OrganizationTeamMutationResponse.model_validate(outcome.response)
    )
    return result


async def delete_organization_mcp_tool(
    arguments: ToolArguments,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Authoritatively hard-delete a Native Organization while preserving global profiles.

    Args:
        arguments: Tool arguments carrying organization_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DeleteOrganizationResponse.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    receipt = await hard_delete_organization(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    result = render_mcp_json(model=receipt)
    return result
