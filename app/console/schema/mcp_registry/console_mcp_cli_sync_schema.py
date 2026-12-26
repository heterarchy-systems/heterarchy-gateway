"""Strict schemas for 3-CLI MCP synchronization status, mutations, and batch preflight."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.types.console_mcp_registry_types import (
    WireMcpCliEngineTarget,
    WireMcpDiagnosticProbeStatus,
    WireMcpServerSlug,
)
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpCliEngineTargetEnum,
    McpRunnerSyncStatusEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_SYNC_CLI_TARGETS_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("connectClis", []),
    ("disconnectClis", []),
    ("workspaceId", None),
)
_PREFLIGHT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("workspaceId", None),
    ("serverIds", None),
)


class McpCliConfigPathsSchema(StrictSchemaModel):
    """Resolved host filesystem paths for Codex, Claude, and Gemini MCP configuration files."""

    codex: Annotated[
        str,
        Field(description="Resolved host path to Codex CLI MCP config.toml."),
    ]
    claude: Annotated[
        str,
        Field(description="Resolved host path to Claude Code CLI ~/.claude.json."),
    ]
    gemini: Annotated[
        str,
        Field(description="Resolved host path to Gemini/Antigravity MCP mcp_config.json."),
    ]


class McpServerCliSyncStatusItem(StrictSchemaModel):
    """Per-server connection status across host Codex, Claude, and Gemini CLI configurations."""

    server_id: Annotated[
        str,
        Field(
            alias="serverId",
            description="Canonical registered MCP server identifier slug.",
        ),
    ]
    codex: Annotated[
        bool,
        Field(description="True when server is active in global or workspace Codex CLI config."),
    ]
    claude: Annotated[
        bool,
        Field(
            description=(
                "True when server is active in Claude Code, Claude Desktop, or workspace .mcp.json."
            ),
        ),
    ]
    gemini: Annotated[
        bool,
        Field(
            description=(
                "True when server is active in Antigravity, Gemini CLI, plugin, or workspace "
                ".gemini/settings.json config."
            ),
        ),
    ]


class McpCliSyncOverviewResponse(StrictSchemaModel):
    """Snapshot of host CLI config paths and per-server 3-CLI connection booleans."""

    cli_config_paths: Annotated[
        McpCliConfigPathsSchema,
        Field(
            alias="cliConfigPaths",
            description="Resolved host config paths for Codex, Claude, and Gemini CLIs.",
        ),
    ]
    servers: Annotated[
        list[McpServerCliSyncStatusItem],
        Field(description="Per-server 3-CLI synchronization statuses ordered by serverId."),
    ]


class SyncMcpServerCliTargetsRequest(StrictSchemaModel):
    """Connect and/or disconnect one registered MCP server across host Codex, Claude, Gemini CLIs."""

    connect_clis: Annotated[
        list[WireMcpCliEngineTarget],
        Field(
            alias="connectClis",
            max_length=16,
            description="Ordered host CLI engines into which this MCP server will be connected.",
        ),
    ]
    disconnect_clis: Annotated[
        list[WireMcpCliEngineTarget],
        Field(
            alias="disconnectClis",
            max_length=16,
            description="Ordered host CLI engines from which this MCP server will be disconnected.",
        ),
    ]
    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="workspaceId",
            description=(
                "Optional target workspace UUID used to scope the returned CLI status overview."
            ),
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional CLI sync request keys.

        Args:
            value: Unvalidated CLI sync JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_SYNC_CLI_TARGETS_OPTIONAL_KEYS)
        return result

    @field_validator("connect_clis", "disconnect_clis")
    @classmethod
    def deduplicate_cli_targets(
        cls,
        value: list[McpCliEngineTargetEnum],
    ) -> list[McpCliEngineTargetEnum]:
        """Deduplicate requested CLI target lists while preserving first-seen order.

        Args:
            value: Validated list of CLI engine targets.
        Return:
            Order-preserving deduplicated list of CLI engine targets.
        """
        result = list(dict.fromkeys(value))
        return result

    @model_validator(mode="after")
    def reject_overlapping_targets(self) -> Self:
        """Reject requests that place the same CLI in both connectClis and disconnectClis.

        Args:
            None.
        Return:
            Validated SyncMcpServerCliTargetsRequest instance.
        """
        overlap = sorted(
            {str(item) for item in self.connect_clis} & {str(item) for item in self.disconnect_clis}
        )
        if overlap:
            joined = ", ".join(overlap)
            raise ValueError(
                f"CLI targets cannot appear in both connectClis and disconnectClis: {joined}"
            )
        result = self
        return result


class McpRegistryPreflightRequest(StrictSchemaModel):
    """Request an auto-syncing batch preflight probe across registered MCP servers."""

    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="workspaceId",
            description="Optional target workspace UUID scoping workspace-bound MCP servers.",
        ),
    ]
    server_ids: Annotated[
        list[WireMcpServerSlug] | None,
        Field(
            alias="serverIds",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS),
            description=(
                "Optional explicit server ID subset to probe; omit to probe all in-scope servers."
            ),
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None values when optional workspaceId or serverIds keys are omitted.

        Args:
            value: Unvalidated batch preflight request JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_PREFLIGHT_OPTIONAL_KEYS)
        return result


class McpServerPreflightItem(StrictSchemaModel):
    """Live preflight reachability, discovered tool names, and sanitized failure detail."""

    server_id: Annotated[
        str,
        Field(
            alias="serverId",
            description="Canonical MCP server identifier slug.",
        ),
    ]
    status: Annotated[
        WireMcpDiagnosticProbeStatus,
        Field(description="Closed preflight reachability status for this MCP server."),
    ]
    tools_count: Annotated[
        int | None,
        Field(
            alias="toolsCount",
            ge=0,
            description="Live tool count reported when preflight succeeded, or null.",
        ),
    ]
    tool_names: Annotated[
        list[str],
        Field(
            alias="toolNames",
            max_length=64,
            description="Bounded list of live MCP tool names discovered when server is ready.",
        ),
    ]
    detail: Annotated[
        str | None,
        Field(
            max_length=240,
            description="Sanitized diagnostic explanation when server is not ready, or null.",
        ),
    ]


class McpRegistryPreflightResponse(StrictSchemaModel):
    """Batch preflight probe result with pre-probe Runner sync reconciliation status."""

    runner_sync_status: Annotated[
        McpRunnerSyncStatusEnum,
        Field(
            alias="runnerSyncStatus",
            description="Runner MCP snapshot sync status observed immediately before probing.",
        ),
    ]
    items: Annotated[
        list[McpServerPreflightItem],
        Field(description="Per-server preflight probe outcomes ordered deterministically."),
    ]
