"""Typed contracts for OAuth 2.0 discovery/registration/token flows and Streamable HTTP MCP."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    MCP_PROTOCOL_VERSION,
    MCP_SCOPES,
    MCP_SUPPORTED_PROTOCOL_VERSIONS,
    OAuthClientAuthMethodEnum,
    OAuthGrantTypeEnum,
)

__all__ = [
    "MCP_PROTOCOL_VERSION",
    "MCP_SCOPES",
    "MCP_SERVER_NAME",
    "MCP_SERVER_VERSION",
    "MCP_SUPPORTED_PROTOCOL_VERSIONS",
    "McpEndpointInfoResponse",
    "McpInitializeResult",
    "McpInstalledSkillItem",
    "McpInstalledSkillsResult",
    "McpJsonRpcError",
    "McpJsonRpcResponse",
    "McpPingResult",
    "McpServerCapabilities",
    "McpServerInfo",
    "McpTextContent",
    "McpToolArrayPropertySchema",
    "McpToolCallResult",
    "McpToolDefinition",
    "McpToolInputSchema",
    "McpToolObjectArrayItemSchema",
    "McpToolPropertySchema",
    "McpToolScalarArrayItemSchema",
    "McpToolsCapability",
    "McpToolsListResult",
    "OAuthAuthorizationServerMetadata",
    "OAuthClientRegistrationRequest",
    "OAuthClientRegistrationResponse",
    "OAuthMcpStatusResponse",
    "OAuthProtectedResourceMetadata",
    "OAuthTokenResponse",
]

MCP_SERVER_NAME = "heterarchy-gateway-mcp"
MCP_SERVER_VERSION = "0.3.0"


class OAuthProtectedResourceMetadata(StrictSchemaModel):
    """RFC 9728 protected resource metadata for the MCP endpoint."""

    resource: Annotated[str, Field(description="Protected MCP resource URL.")]
    authorization_servers: Annotated[list[str], Field(description="Authorization servers.")]
    bearer_methods_supported: Annotated[list[str], Field(description="Bearer methods.")]
    scopes_supported: Annotated[list[str], Field(description="Supported scopes.")]
    resource_documentation: Annotated[str, Field(description="Documentation URL.")]


class OAuthAuthorizationServerMetadata(StrictSchemaModel):
    """RFC 8414 authorization server metadata."""

    issuer: Annotated[str, Field(description="Issuer identifier.")]
    authorization_endpoint: Annotated[str, Field(description="Authorization endpoint.")]
    token_endpoint: Annotated[str, Field(description="Token endpoint.")]
    registration_endpoint: Annotated[str, Field(description="Dynamic registration endpoint.")]
    scopes_supported: Annotated[list[str], Field(description="Supported scopes.")]
    response_types_supported: Annotated[list[str], Field(description="Response types.")]
    grant_types_supported: Annotated[list[str], Field(description="Grant types.")]
    token_endpoint_auth_methods_supported: Annotated[
        list[str], Field(description="Token endpoint client authentication methods.")
    ]
    code_challenge_methods_supported: Annotated[
        list[str], Field(description="PKCE code challenge methods.")
    ]


class OAuthClientRegistrationRequest(ConsoleInputModel):
    """RFC 7591 dynamic client registration request (unknown client metadata is ignored)."""

    client_name: Annotated[str, Field(description="Client display name.", max_length=200)] = (
        "MCP Client"
    )
    redirect_uris: Annotated[
        tuple[Annotated[str, Field(max_length=2048)], ...],
        Field(description="Registered OAuth redirect URIs.", max_length=32),
    ] = ()
    grant_types: Annotated[tuple[str, ...], Field(description="Allowed OAuth grant types.")] = (
        OAuthGrantTypeEnum.AUTHORIZATION_CODE.value,
        OAuthGrantTypeEnum.REFRESH_TOKEN.value,
    )
    response_types: Annotated[
        tuple[str, ...], Field(description="Allowed OAuth response types.")
    ] = ("code",)
    token_endpoint_auth_method: Annotated[
        str, Field(description="Token endpoint client auth method.", max_length=64)
    ] = OAuthClientAuthMethodEnum.NONE.value
    scope: Annotated[
        str, Field(description="Requested space-delimited scope string.", max_length=400)
    ] = " ".join(MCP_SCOPES)


class OAuthClientRegistrationResponse(StrictSchemaModel):
    """RFC 7591 client information response."""

    client_id: Annotated[str, Field(description="Issued client identifier.")]
    client_secret: Annotated[
        str | None, Field(description="Issued secret for confidential clients only.")
    ]
    client_name: Annotated[str, Field(description="Client name.")]
    redirect_uris: Annotated[list[str], Field(description="Registered redirect URIs.")]
    grant_types: Annotated[list[str], Field(description="Allowed grant types.")]
    response_types: Annotated[list[str], Field(description="Allowed response types.")]
    token_endpoint_auth_method: Annotated[str, Field(description="Client auth method.")]
    client_id_issued_at: Annotated[int, Field(description="Issue time in epoch seconds.")]
    client_secret_expires_at: Annotated[
        int | None, Field(description="0 when the secret never expires; absent otherwise.")
    ]


class OAuthTokenResponse(StrictSchemaModel):
    """RFC 6749 access token response."""

    access_token: Annotated[str, Field(description="Bearer access token.")]
    token_type: Annotated[str, Field(description="Token type (Bearer).")]
    expires_in: Annotated[int, Field(description="Lifetime in seconds.")]
    scope: Annotated[str, Field(description="Granted scopes.")]
    refresh_token: Annotated[str | None, Field(description="Refresh token when issued.")]


class McpEndpointInfoResponse(StrictSchemaModel):
    """Human/tool readable description of the MCP endpoint."""

    protocol_version: Annotated[str, Field(description="MCP protocol version.")]
    server_name: Annotated[str, Field(description="MCP server name.")]
    server_version: Annotated[str, Field(description="MCP server version.")]
    transport: Annotated[str, Field(description="MCP transport.")]
    oauth_protected_resource: Annotated[str, Field(description="Protected resource metadata.")]
    tools: Annotated[list[str], Field(description="Exposed tool names.")]


class OAuthMcpStatusResponse(StrictSchemaModel):
    """OAuth + MCP integration status for the console."""

    protected_resource_url: Annotated[str, Field(description="Protected resource metadata URL.")]
    authorization_server_url: Annotated[str, Field(description="Authorization server URL.")]
    mcp_endpoint_url: Annotated[str, Field(description="Streamable HTTP MCP endpoint.")]
    oauth_enabled: Annotated[bool, Field(description="Whether OAuth flows are served.")]
    registered_clients_count: Annotated[int, Field(description="Registered clients.", ge=0)]
    active_tokens_count: Annotated[int, Field(description="Active access tokens.", ge=0)]
    supported_scopes: Annotated[list[str], Field(description="Supported scopes.")]
    mcp_tools: Annotated[list[str], Field(description="Exposed MCP tools.")]


class McpToolPropertySchema(StrictSchemaModel):
    """JSON Schema of one scalar tool argument."""

    type: Annotated[str, Field(description="JSON type.")]
    description: Annotated[str, Field(description="Argument description.")]


class McpToolScalarArrayItemSchema(StrictSchemaModel):
    """JSON Schema of scalar elements inside an array-typed MCP tool argument."""

    type: Annotated[str, Field(description="JSON scalar type for each array element.")]


class McpToolObjectArrayItemSchema(StrictSchemaModel):
    """JSON Schema of object elements inside an array-typed MCP tool argument."""

    type: Annotated[str, Field(description="Always object.")]
    properties: Annotated[
        dict[str, McpToolPropertySchema],
        Field(description="Properties of each object element."),
    ]
    required: Annotated[list[str], Field(description="Required keys for each object element.")]
    additional_properties: Annotated[bool, Field(serialization_alias="additionalProperties")]


class McpToolArrayPropertySchema(StrictSchemaModel):
    """JSON Schema of one array-typed MCP tool argument with explicit item typing."""

    type: Annotated[str, Field(description="Always array.")]
    description: Annotated[str, Field(description="Argument description.")]
    items: Annotated[
        McpToolScalarArrayItemSchema | McpToolObjectArrayItemSchema,
        Field(description="JSON Schema for array elements."),
    ]


class McpInstalledSkillItem(StrictSchemaModel):
    """One deduplicated skill discovered from Antigravity or Codex local skill directories."""

    id: Annotated[str, Field(description="Canonical skill folder identifier.")]
    name: Annotated[str, Field(description="Skill display name from SKILL.md frontmatter.")]
    description: Annotated[str, Field(description="Skill summary from SKILL.md frontmatter.")]
    clients: Annotated[
        list[str],
        Field(description="Sorted list of installed clients carrying this skill."),
    ]
    is_persona: Annotated[
        bool,
        Field(description="True when the skill ID starts with 'persona-'."),
    ]


class McpInstalledSkillsResult(StrictSchemaModel):
    """Deduplicated inventory of installed skills returned by heterarchy_list_installed_skills."""

    skills: Annotated[
        list[McpInstalledSkillItem],
        Field(description="Discovered installed skills (persona skills first, then alphabetical)."),
    ]
    total: Annotated[int, Field(description="Total number of returned skills.", ge=0)]
    persona_count: Annotated[
        int,
        Field(description="Number of returned skills whose ID starts with 'persona-'.", ge=0),
    ]


class McpToolInputSchema(StrictSchemaModel):
    """JSON Schema of tool arguments."""

    type: Annotated[str, Field(description="Always object.")]
    properties: Annotated[
        dict[str, McpToolPropertySchema | McpToolArrayPropertySchema],
        Field(description="Arguments."),
    ]
    required: Annotated[list[str], Field(description="Required arguments.")]
    additional_properties: Annotated[bool, Field(serialization_alias="additionalProperties")]


class McpToolDefinition(StrictSchemaModel):
    """MCP tool definition."""

    name: Annotated[str, Field(description="Tool name.")]
    description: Annotated[str, Field(description="Tool description.")]
    input_schema: Annotated[McpToolInputSchema, Field(serialization_alias="inputSchema")]


class McpToolsCapability(StrictSchemaModel):
    """Tools capability flags."""

    list_changed: Annotated[bool, Field(serialization_alias="listChanged")]


class McpServerCapabilities(StrictSchemaModel):
    """Server capabilities advertised on initialize."""

    tools: Annotated[McpToolsCapability, Field(description="Tools capability.")]


class McpServerInfo(StrictSchemaModel):
    """Server implementation info."""

    name: Annotated[str, Field(description="Server name.")]
    version: Annotated[str, Field(description="Server version.")]


class McpInitializeResult(StrictSchemaModel):
    """Result of the initialize request."""

    protocol_version: Annotated[str, Field(serialization_alias="protocolVersion")]
    capabilities: Annotated[McpServerCapabilities, Field(description="Capabilities.")]
    server_info: Annotated[McpServerInfo, Field(serialization_alias="serverInfo")]
    instructions: Annotated[str, Field(description="Usage instructions.")]


class McpToolsListResult(StrictSchemaModel):
    """Result of tools/list."""

    tools: Annotated[list[McpToolDefinition], Field(description="Tools.")]


class McpTextContent(StrictSchemaModel):
    """Text content block."""

    type: Annotated[str, Field(description="Always text.")]
    text: Annotated[str, Field(description="Text payload.")]


class McpToolCallResult(StrictSchemaModel):
    """Result of tools/call."""

    content: Annotated[list[McpTextContent], Field(description="Content blocks.")]
    is_error: Annotated[bool, Field(serialization_alias="isError")]


class McpPingResult(StrictSchemaModel):
    """Empty result of ping."""


class McpJsonRpcError(StrictSchemaModel):
    """JSON-RPC 2.0 error object."""

    code: Annotated[int, Field(description="JSON-RPC error code.")]
    message: Annotated[str, Field(description="Error message.")]


class McpJsonRpcResponse(StrictSchemaModel):
    """JSON-RPC 2.0 response envelope (None members are omitted on the wire)."""

    jsonrpc: Annotated[str, Field(description="Always 2.0.")]
    id: Annotated[int | str | None, Field(description="Request id.")]
    result: Annotated[
        McpInitializeResult | McpToolsListResult | McpToolCallResult | McpPingResult | None,
        Field(description="Successful result."),
    ]
    error: Annotated[McpJsonRpcError | None, Field(description="Error object.")]
