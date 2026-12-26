"""Strict schemas for R2 pre-registered unified MCP catalog and role-scope mounts."""

import unicodedata
from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.mcp_registry.console_mcp_discovery_schema import (
    DiscoveredMcpCandidateItem,
)
from app.console.schema.mcp_registry.console_mcp_registry_validators import (
    normalize_mcp_workspace_ids,
    validate_mcp_server_payload,
)
from app.console.schema.mcp_registry.console_mcp_transport_schema import (
    McpTransportSpec,
    build_mcp_transport_spec,
)
from app.console.schema.types.console_mcp_registry_types import (
    WireMcpAccessClass,
    WireMcpDiagnosticProbeStatus,
    WireMcpRegistryTransport,
    WireMcpRoleScopeTarget,
    WireMcpScope,
    WireMcpServerSlug,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpDiagnosticProbeStatusEnum,
    McpRegistryTransportEnum,
    McpRunnerSyncStatusEnum,
    McpScopeEnum,
    McpToolAccessEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_UPSERT_MCP_SERVER_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("displayName", None),
    ("command", None),
    ("args", []),
    ("url", None),
    ("envKeys", []),
    ("pinnedTools", None),
    ("scope", McpScopeEnum.GLOBAL.value),
    ("workspaceIds", []),
    ("enabled", True),
    ("description", ""),
)


class McpPinnedToolSchema(StrictSchemaModel):
    """One operator-reviewed Runner tool name, schema hash, and access level."""

    tool_name: Annotated[
        str,
        Field(
            alias="toolName",
            min_length=1,
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_MCP_TOOL_NAME_CHARS),
            description="Exact tool name returned by the reviewed MCP server.",
        ),
    ]
    input_schema_hash: Annotated[
        str,
        Field(
            alias="inputSchemaHash",
            min_length=64,
            max_length=64,
            pattern=r"^[0-9a-fA-F]{64}$",
            description="SHA-256 hash of the exact canonical input schema.",
        ),
    ]
    access: Annotated[
        Literal["READ", "WRITE"],
        Field(description="Explicit reviewed tool access, READ or WRITE."),
    ]

    @field_validator("tool_name")
    @classmethod
    def preserve_exact_tool_name(cls, value: str) -> str:
        """Keep the reviewed MCP tool name exact and bounded.

        Args:
            value: Exact tool name received from the owner.
        Return:
            Validated tool name unchanged.
        """
        if (
            value != value.strip()
            or len(value.encode("utf-8"))
            > int(ConsoleMcpRegistryBudgetEnum.MAX_MCP_TOOL_NAME_CHARS)
            or any(unicodedata.category(character) == "Cc" for character in value)
        ):
            raise ValueError("toolName must be exact, bounded, and free of control characters")
        return value

    @field_validator("input_schema_hash")
    @classmethod
    def canonicalize_input_schema_hash(cls, value: str) -> str:
        """Canonicalize the reviewed Runner schema digest to lowercase.

        Args:
            value: Sixty-four-character hexadecimal SHA-256 digest.
        Return:
            Canonical lowercase hexadecimal digest.
        """
        result = value.lower()
        return result


def mcp_pin_set_rejection_reason(
    *,
    access_class: McpAccessClassEnum,
    transport: McpRegistryTransportEnum,
    url: str | None,
    pinned_tools: list[McpPinnedToolSchema],
) -> str | None:
    """Return a rejection reason if a pin list violates Runner access, duplicate, or TLS rules.

    Args:
        access_class: Validated MCP server access class.
        transport: Validated MCP server transport.
        url: Optional HTTP(S) MCP endpoint URL.
        pinned_tools: Candidate operator-reviewed tool pin entries.
    Return:
        Human-readable rejection message, or None when the pin list is valid.
    """
    names = [pin.tool_name for pin in pinned_tools]
    duplicate_message = (
        "pinnedTools must not contain duplicate toolName entries"
        if len(names) != len(set(names))
        else None
    )
    access_message = (
        "read_only MCP servers cannot contain WRITE tool pins"
        if access_class == McpAccessClassEnum.READ_ONLY
        and any(pin.access == McpToolAccessEnum.WRITE.value for pin in pinned_tools)
        else None
    )
    tls_message = (
        "Runner cannot enforce pinned tools over HTTPS MCP endpoints"
        if pinned_tools
        and transport == McpRegistryTransportEnum.STREAMABLE_HTTP
        and url is not None
        and url.strip().lower().startswith("https://")
        else None
    )
    return next(
        (message for message in (duplicate_message, access_message, tls_message) if message),
        None,
    )


class McpServerPinFilterSchema(StrictSchemaModel):
    """Filter one pin list through Runner access, duplicate, and TLS contracts."""

    access_class: McpAccessClassEnum
    transport: McpRegistryTransportEnum
    url: str | None
    pinned_tools: list[McpPinnedToolSchema]

    @model_validator(mode="after")
    def validate_pin_contract(self) -> Self:
        """Reject duplicate, mismatched, or Runner-unsupported reviewed pins.

        Args:
            None.
        Return:
            The unchanged validated pin filter.
        """
        failure = mcp_pin_set_rejection_reason(
            access_class=self.access_class,
            transport=self.transport,
            url=self.url,
            pinned_tools=self.pinned_tools,
        )
        if failure is not None:
            raise ValueError(failure)
        return self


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
    pinned_tools: Annotated[
        list[McpPinnedToolSchema] | None,
        Field(
            alias="pinnedTools",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_PINNED_TOOLS),
            description=(
                "Optional explicit reviewed tool pins. Omission preserves existing pins on "
                "an unchanged target, while an empty list explicitly clears them."
            ),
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
        McpServerPinFilterSchema(
            access_class=McpAccessClassEnum(self.access_class),
            transport=McpRegistryTransportEnum(self.transport),
            url=self.url,
            pinned_tools=self.pinned_tools or [],
        )
        _ = self.to_transport_spec()
        result = self
        return result

    def to_transport_spec(self) -> McpTransportSpec:
        """Convert validated flat transport fields into the closed McpTransportSpec union.

        Args:
            None.
        Return:
            StdioMcpTransportSpec or StreamableHttpMcpTransportSpec.
        """
        result = build_mcp_transport_spec(
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
        )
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
    pinned_tools: Annotated[
        list[McpPinnedToolSchema],
        Field(
            alias="pinnedTools",
            description="Explicit reviewed per-tool access pins persisted in the Gateway registry.",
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

    def to_transport_spec(self) -> McpTransportSpec:
        """Convert persisted catalog transport fields into the closed McpTransportSpec union.

        Args:
            None.
        Return:
            StdioMcpTransportSpec or StreamableHttpMcpTransportSpec.
        """
        result = build_mcp_transport_spec(
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
        )
        return result


class ConsoleMcpRegistryProbeRequest(StrictSchemaModel):
    """Request one manual, read-only MCP registry diagnostic."""

    workspace_id: Annotated[NonNilCanonicalDagRunUUID | None, Field(alias="workspaceId")]

    @model_validator(mode="before")
    @classmethod
    def fill_optional_workspace_id(cls, value: JsonValue) -> JsonValue:
        """Normalize an omitted workspaceId to the explicit nullable wire value.

        Args:
            value: Unvalidated diagnostic request payload.
        Return:
            Request payload with an explicit workspaceId field.
        """
        result = fill_optional_wire_keys(value=value, defaults=(("workspaceId", None),))
        return result


class ConsoleMcpRegistryProbeResponse(StrictSchemaModel):
    """Closed MCP diagnostic projection that excludes tools and upstream details."""

    server_id: Annotated[WireMcpServerSlug, Field(alias="serverId")]
    status: Annotated[
        WireMcpDiagnosticProbeStatus,
        Field(description="Closed result of one persisted MCP diagnostic probe."),
    ]
    tools_count: Annotated[int | None, Field(alias="toolsCount", ge=0)]

    @model_validator(mode="after")
    def validate_tools_count(self) -> Self:
        """Expose a count only after the MCP initialize and tools/list exchange completed.

        Args:
            None.
        Return:
            Validated closed diagnostic response.
        """
        if (self.status == McpDiagnosticProbeStatusEnum.READY.value) != (
            self.tools_count is not None
        ):
            raise ValueError("toolsCount is present only for ready MCP probes")
        return self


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

    runner_sync_status: Annotated[
        McpRunnerSyncStatusEnum,
        Field(
            alias="runnerSyncStatus",
            description=(
                "Current request's Runner config snapshot status. 'applied' confirms the "
                "submitted configuration was echoed by Runner and does not imply server "
                "connectivity or authentication."
            ),
        ),
    ]
    runner_sync_snapshot_hash: Annotated[
        str | None,
        Field(
            alias="runnerSyncSnapshotHash",
            description=(
                "Hash of the exact full MCP config snapshot sent to Runner, or null when "
                "the current response did not attempt a Runner sync."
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
    """Runner-eligible workspace/role config projection, not a connection or auth receipt."""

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
        Field(
            alias="mountedServers",
            description=(
                "Enabled Runner-eligible configurations selected for this scope; auth and live "
                "connection are not verified here."
            ),
        ),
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
            description=(
                "In-scope server IDs excluded by enabled/access policy or unavailable to Runner."
            ),
        ),
    ]
    mcp_profile_hash: Annotated[
        str,
        Field(
            alias="mcpProfileHash",
            description="Deterministic profile digest compatible with Runner mcp_profile_hash.",
        ),
    ]
