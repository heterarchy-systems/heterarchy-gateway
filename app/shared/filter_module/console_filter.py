"""Query filter schemas for Console discussion and OAuth authorization routes."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    MCP_SCOPES,
    OAuthPkceMethodEnum,
)
from app.shared.types.base_types import JsonValue


class OAuthAuthorizeQueryFilter(BaseFilter):
    """Query parameter filter for GET /oauth/authorize (RFC 6749 + PKCE)."""

    client_id: Annotated[
        str,
        Field(description="OAuth 2.0 client identifier.", max_length=200),
    ] = ""
    redirect_uri: Annotated[
        str,
        Field(description="Registered OAuth 2.0 redirect URI.", max_length=2048),
    ] = ""
    response_type: Annotated[
        str,
        Field(description="OAuth 2.0 response type (code).", max_length=32),
    ] = "code"
    state: Annotated[
        str,
        Field(description="Opaque client CSRF state parameter.", max_length=1024),
    ] = ""
    code_challenge: Annotated[
        str,
        Field(description="PKCE code challenge.", max_length=256),
    ] = ""
    code_challenge_method: Annotated[
        str,
        Field(description="PKCE code challenge method (S256 or plain).", max_length=16),
    ] = OAuthPkceMethodEnum.S256.value
    scope: Annotated[
        str,
        Field(description="Requested space-delimited OAuth 2.0 scopes.", max_length=400),
    ] = " ".join(MCP_SCOPES)
    resource: Annotated[
        str,
        Field(
            description="Optional RFC 8707 target MCP resource URI indicator.",
            max_length=2048,
        ),
    ] = ""


class DiscussionHarnessPresetFilter(BaseFilter):
    """Optional preset selector filter for GET /diagnostics/console/discussion/harness."""

    preset: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=64,
            description="Optional Discussion harness preset slug.",
        ),
    ] = None


class DiscussionListWorkspaceFilter(BaseFilter):
    """Optional workspace filter for GET /diagnostics/console/discussions."""

    workspace_id: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=128,
            description="Optional Workspace identifier scoping returned discussions.",
        ),
    ] = None


class UpstreamDiscussionListFilter(BaseFilter):
    """Optional camelCase workspace query filter forwarded to Orchestration GET /v1/discussions."""

    workspace_id: Annotated[
        str | None,
        Field(
            alias="workspaceId",
            min_length=1,
            max_length=128,
            description="Optional Workspace identifier scoping returned discussions.",
        ),
    ] = None


class RunnerRunOptionalFilter(BaseFilter):
    """Optional Runner run fields omitted from request JSON when unset."""

    env_context: Annotated[
        dict[str, str] | None,
        Field(description="Optional canonical workspace env context."),
    ] = None
    mcp_profile_hash: Annotated[
        str | None,
        Field(description="Optional MCP profile hash isolating warm sessions."),
    ] = None
    mcp_mount_policy: Annotated[
        dict[str, JsonValue] | None,
        Field(description="Optional per-run MCP mount policy."),
    ] = None


class ForkDiscussionSkillsOptionalFilter(BaseFilter):
    """Optional resolved skill fields omitted from ForkDiscussion request body when unset."""

    attached_skills: Annotated[
        list[JsonValue] | None,
        Field(alias="attachedSkills", description="Optional resolved room attached skills."),
    ] = None
    skill_instructions: Annotated[
        list[JsonValue] | None,
        Field(
            alias="skillInstructions", description="Optional resolved skill instruction payloads."
        ),
    ] = None
