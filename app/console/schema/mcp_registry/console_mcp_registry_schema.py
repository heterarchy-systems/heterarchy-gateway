"""Strict schemas for R2 pre-registered unified MCP catalog and role-scope mounts."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.mcp_registry.console_mcp_discovery_schema import (
    DiscoveredMcpCandidateItem,
)
from app.console.schema.mcp_registry.console_mcp_registry_validators import (
    normalize_mcp_workspace_ids,
    validate_mcp_server_payload,
)
from app.console.schema.types.console_mcp_registry_types import (
    WireMcpAccessClass,
    WireMcpRegistryTransport,
    WireMcpRoleScopeTarget,
    WireMcpScope,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

type WireMcpServerSlug = Annotated[
    str,
    Field(
        min_length=1,
        max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVER_ID_CHARS),
        pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$",
    ),
]

_UPSERT_MCP_SERVER_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("displayName", None),
    ("command", None),
    ("args", []),
    ("url", None),
    ("envKeys", []),
    ("scope", McpScopeEnum.GLOBAL.value),
    ("workspaceIds", []),
    ("enabled", True),
    ("description", ""),
)
_RESOLVE_ROLE_MOUNT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("requestedServerIds", None),
    ("workspaceId", None),
)


class UpsertMcpRegistryServerRequest(StrictSchemaModel):
    """Register or update one pre-registered unified MCP server without storing secrets."""

    server_id: Annotated[
        WireMcpServerSlug,
        Field(
            alias="serverId",
            description="Canonical lowercase server identifier slug.",
        ),
    ]
    display_name: Annotated[
        str | None,
        Field(
            alias="displayName",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_DISPLAY_NAME_CHARS),
            description="Optional display title (defaults to serverId).",
        ),
    ]
    transport: Annotated[
        WireMcpRegistryTransport,
        Field(description="Transport mode: stdio or streamable_http."),
    ]
    command: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_COMMAND_CHARS),
            description="Executable binary or wrapper command for stdio servers.",
        ),
    ]
    args: Annotated[
        list[Annotated[str, Field(max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARG_CHARS))]],
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARGS),
            description="Command arguments for stdio servers.",
        ),
    ]
    url: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_URL_CHARS),
            description="Streamable HTTP endpoint URL.",
        ),
    ]
    env_keys: Annotated[
        list[str],
        Field(
            alias="envKeys",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ENV_KEYS),
            description="Redacted allowlist of environment variable names only (no secret values).",
        ),
    ]
    access_class: Annotated[
        WireMcpAccessClass,
        Field(
            alias="accessClass",
            description="Risk classification: read_only or write_capable.",
        ),
    ]
    scope: Annotated[
        WireMcpScope,
        Field(description="Applicability scope: global or workspace."),
    ]
    workspace_ids: Annotated[
        list[str],
        Field(
            alias="workspaceIds",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_WORKSPACE_IDS),
            description="Unique canonical non-nil workspace UUIDs when scope is workspace.",
        ),
    ]
    enabled: Annotated[bool, Field(description="Whether server is active for eligible mounts.")]
    description: Annotated[
        str,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_DESCRIPTION_CHARS),
            description="Short description of provided tools.",
        ),
    ]

    @field_validator("workspace_ids")
    @classmethod
    def canonicalize_workspace_ids(cls, value: list[str]) -> list[str]:
        """Validate and lowercase-canonicalize workspace UUID bindings.

        Args:
            value: Raw list of workspace UUID strings.
        Return:
            Canonical lowercase non-nil UUID strings.
        """
        result = normalize_mcp_workspace_ids(workspace_ids=value)
        return result

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional MCP server registration keys.

        Args:
            value: Unvalidated MCP server upsert JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_UPSERT_MCP_SERVER_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_server_config(self) -> Self:
        """Validate transport consistency, scope bindings, envKeys redaction, and hygiene.

        Args:
            None.
        Return:
            Validated UpsertMcpRegistryServerRequest instance.
        """
        validate_mcp_server_payload(
            server_id=self.server_id,
            display_name=self.display_name,
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
            env_keys=self.env_keys,
            scope=McpScopeEnum(self.scope),
            workspace_ids=self.workspace_ids,
            description=self.description,
        )
        result = self
        return result


class ConsoleMcpServerItem(StrictSchemaModel):
    """Canonical redacted projection of one pre-registered MCP server."""

    server_id: Annotated[str, Field(alias="serverId")]
    display_name: Annotated[str, Field(alias="displayName")]
    transport: Annotated[WireMcpRegistryTransport, Field(description="stdio or streamable_http.")]
    command: Annotated[str | None, Field(description="Stdio executable command or null.")]
    args: Annotated[list[str], Field(description="Stdio arguments (empty for streamable_http).")]
    url: Annotated[str | None, Field(description="Streamable HTTP URL or null.")]
    env_keys: Annotated[
        list[str],
        Field(
            alias="envKeys", description="Redacted env variable keys only (secret values omitted)."
        ),
    ]
    access_class: Annotated[
        WireMcpAccessClass,
        Field(alias="accessClass", description="read_only or write_capable."),
    ]
    scope: Annotated[WireMcpScope, Field(description="global or workspace scope.")]
    workspace_ids: Annotated[
        list[str],
        Field(
            alias="workspaceIds",
            description="Canonical non-nil workspace UUIDs bound when scope is workspace.",
        ),
    ]
    enabled: Annotated[bool, Field(description="Whether enabled in the unified catalog.")]
    description: Annotated[str, Field(description="Server capability description.")]
    updated_at_ms: Annotated[int, Field(alias="updatedAtMs", ge=0)]


class ConsoleMcpRegistryResponse(StrictSchemaModel):
    """Complete or workspace-filtered unified MCP catalog ordered deterministically by serverId."""

    servers: Annotated[
        list[ConsoleMcpServerItem],
        Field(description="Registered unified MCP catalog servers with redacted envKeys."),
    ]
    catalog_profile_hash: Annotated[
        str,
        Field(
            alias="catalogProfileHash",
            description="Deterministic SHA-256 fingerprint of enabled catalog servers.",
        ),
    ]
    discovered_candidates: Annotated[
        list[DiscoveredMcpCandidateItem],
        Field(
            alias="discoveredCandidates",
            description=(
                "Discovered local, built-in, and workspace MCP candidates when "
                "includeDiscovered=true."
            ),
        ),
    ]


class ResolveMcpRoleMountRequest(StrictSchemaModel):
    """Request workspace- and role-scoped MCP mount resolution."""

    role: Annotated[
        WireMcpRoleScopeTarget,
        Field(description="Target execution role (chat or DAG 6-role handle)."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="workspaceId",
            description="Optional target workspace UUID for workspace scope filtering.",
        ),
    ]
    requested_server_ids: Annotated[
        list[WireMcpServerSlug] | None,
        Field(
            alias="requestedServerIds",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS),
            description="Optional explicit subset; rejects out-of-scope or forbidden mounts.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply None when optional requestedServerIds or workspaceId keys are omitted.

        Args:
            value: Unvalidated role-mount resolution JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_RESOLVE_ROLE_MOUNT_OPTIONAL_KEYS)
        return result


class ResolveMcpRoleMountResponse(StrictSchemaModel):
    """Workspace- and role-filtered MCP mount set safe for heterarchy-runner warm injection."""

    role: Annotated[WireMcpRoleScopeTarget, Field(description="Evaluated target role.")]
    workspace_id: Annotated[
        str | None,
        Field(
            alias="workspaceId",
            description="Evaluated target workspace UUID or null when global-only.",
        ),
    ]
    read_only_enforced: Annotated[
        bool,
        Field(
            alias="readOnlyEnforced",
            description="True when role requires read_only MCP servers exclusively.",
        ),
    ]
    mounted_servers: Annotated[
        list[ConsoleMcpServerItem],
        Field(alias="mountedServers", description="Enabled MCP servers permitted for this mount."),
    ]
    out_of_scope_server_ids: Annotated[
        list[str],
        Field(
            alias="outOfScopeServerIds",
            description="Server IDs excluded due to workspace scope mismatch.",
        ),
    ]
    excluded_server_ids: Annotated[
        list[str],
        Field(
            alias="excludedServerIds",
            description="In-scope server IDs excluded due to disabled flag or role policy.",
        ),
    ]
    mcp_profile_hash: Annotated[
        str,
        Field(
            alias="mcpProfileHash",
            description="Deterministic profile digest compatible with Runner mcp_profile_hash.",
        ),
    ]
