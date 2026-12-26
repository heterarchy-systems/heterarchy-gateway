"""Strict discovery candidate schema for R2 unified MCP 1-click import."""

from typing import Annotated

from pydantic import Field

from app.console.schema.mcp_registry.console_mcp_transport_schema import (
    McpTransportSpec,
    build_mcp_transport_spec,
)
from app.console.schema.types.console_mcp_registry_types import (
    WireMcpAccessClass,
    WireMcpDiscoverySource,
    WireMcpRegistryTransport,
    WireMcpScope,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
)


class DiscoveredMcpCandidateItem(StrictSchemaModel):
    """One auto-discovered local, built-in, or workspace MCP server candidate."""

    server_id: Annotated[
        str,
        Field(
            alias="serverId",
            description="Canonical lowercase server identifier slug.",
        ),
    ]
    display_name: Annotated[
        str,
        Field(
            alias="displayName",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_DISPLAY_NAME_CHARS),
            description="Human-readable server display title.",
        ),
    ]
    source: Annotated[
        WireMcpDiscoverySource,
        Field(
            description=(
                "Discovery origin: heterarchy_builtin, codex_global, claude_global, "
                "antigravity_global, or workspace_config."
            ),
        ),
    ]
    source_path: Annotated[
        str,
        Field(
            alias="sourcePath",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SOURCE_PATH_CHARS),
            description="Configuration path or built-in URI where this candidate was found.",
        ),
    ]
    transport: Annotated[
        WireMcpRegistryTransport,
        Field(description="Transport mode: stdio or streamable_http."),
    ]
    command: Annotated[
        str | None,
        Field(description="Resolved stdio executable path/command, or null."),
    ]
    args: Annotated[
        list[str],
        Field(description="Stdio command arguments (empty for streamable_http)."),
    ]
    url: Annotated[
        str | None,
        Field(description="Streamable HTTP endpoint URL, or null."),
    ]
    env_keys: Annotated[
        list[str],
        Field(
            alias="envKeys",
            description="Redacted environment variable names only (secret values never exposed).",
        ),
    ]
    suggested_access_class: Annotated[
        WireMcpAccessClass,
        Field(
            alias="suggestedAccessClass",
            description="Suggested capability tier: read_only or write_capable.",
        ),
    ]
    suggested_scope: Annotated[
        WireMcpScope,
        Field(
            alias="suggestedScope",
            description="Suggested applicability scope: global or workspace.",
        ),
    ]
    suggested_workspace_ids: Annotated[
        list[str],
        Field(
            alias="suggestedWorkspaceIds",
            description="Suggested canonical workspace UUIDs when suggestedScope is workspace.",
        ),
    ]
    description: Annotated[
        str,
        Field(description="Sanitized capability description."),
    ]
    already_registered: Annotated[
        bool,
        Field(
            alias="alreadyRegistered",
            description="True when serverId is already registered in the Console catalog.",
        ),
    ]
    importable: Annotated[
        bool,
        Field(description="True when candidate satisfies catalog upsert rules cleanly."),
    ]
    unimportable_reason: Annotated[
        str | None,
        Field(
            alias="unimportableReason",
            description="Sanitized validation failure detail when importable is false.",
        ),
    ]

    def to_transport_spec(self) -> McpTransportSpec | None:
        """Convert an importable candidate into a closed McpTransportSpec union, or None.

        Args:
            None.
        Return:
            Validated McpTransportSpec when importable, else None.
        """
        if not self.importable:
            return None
        result = build_mcp_transport_spec(
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
        )
        return result
