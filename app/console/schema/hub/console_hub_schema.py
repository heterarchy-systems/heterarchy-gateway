"""Schemas for console MCP connections, skills, skill packages, schedules, and item metadata."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.base_types import JsonValue
from app.shared.types.wire_scalar_types import (
    parse_wire_uuid,
    reject_control_chars,
    require_clean_absolute_path,
    require_non_blank_str,
    require_non_nil_uuid,
)


class McpConnectionItem(StrictSchemaModel):
    """One discovered or configured MCP server entry in Codex or Antigravity."""

    id: Annotated[str, Field(description="Stable MCP server identifier.")]
    name: Annotated[str, Field(description="Display name of the MCP server.")]
    client: Annotated[str, Field(description="Client owner: codex or antigravity.")]
    transport: Annotated[str, Field(description="Transport kind: http, stdio, or plugin.")]
    endpoint: Annotated[str, Field(description="URL or command summary for this MCP server.")]
    enabled: Annotated[bool, Field(description="Whether the MCP server is currently enabled.")]
    source_path: Annotated[str, Field(description="Configuration file where this entry lives.")]
    description: Annotated[str, Field(description="Short summary of the MCP capability.")]


class McpCatalogTemplate(StrictSchemaModel):
    """Discovered MCP server catalog entry across Codex and Antigravity."""

    id: Annotated[str, Field(description="Catalog template identifier.")]
    name: Annotated[str, Field(description="Display name of the MCP integration.")]
    description: Annotated[str, Field(description="Description of provided tools and workflow.")]
    transport: Annotated[str, Field(description="Transport type: http or stdio.")]
    endpoint: Annotated[str, Field(description="Default URL or command for connecting.")]
    auth_kind: Annotated[str, Field(description="Authentication mode: none, oauth, or bearer.")]
    connected_codex: Annotated[bool, Field(description="Whether currently connected in Codex.")]
    connected_antigravity: Annotated[
        bool, Field(description="Whether currently connected in Antigravity.")
    ]


class McpConnectionsResponse(StrictSchemaModel):
    """Combined Codex and Antigravity MCP server inventories and catalog."""

    codex_config_path: Annotated[str, Field(description="Path to ~/.codex/config.toml.")]
    antigravity_config_path: Annotated[
        str, Field(description="Path to ~/.gemini/antigravity/mcp_config.json.")
    ]
    codex_servers: Annotated[
        list[McpConnectionItem], Field(description="MCP servers registered in Codex.")
    ]
    antigravity_servers: Annotated[
        list[McpConnectionItem], Field(description="MCP servers registered in Antigravity.")
    ]
    catalog: Annotated[
        list[McpCatalogTemplate], Field(description="Connectable MCP catalog templates.")
    ]


class UpsertMcpConnectionRequest(StrictSchemaModel):
    """Request payload to connect or register an MCP server in Codex, Antigravity, or both."""

    id: Annotated[str, Field(description="Server identifier slug.", min_length=1, max_length=80)]
    name: Annotated[str, Field(description="Display name.", min_length=1, max_length=120)]
    description: Annotated[str, Field(description="Optional description.", max_length=400)]
    transport: Annotated[
        str, Field(description="Connection mode: url, tunnel, or stdio.", min_length=1)
    ]
    endpoint: Annotated[
        str, Field(description="Server URL or executable command.", min_length=1, max_length=512)
    ]
    auth_kind: Annotated[
        str, Field(description="Auth mode: OAuth, Bearer, or None.", min_length=1, max_length=40)
    ]
    target: Annotated[
        str,
        Field(description="Target client scope: both, codex, or antigravity."),
    ]

    @field_validator(
        "id",
        "name",
        "description",
        "transport",
        "endpoint",
        "auth_kind",
        "target",
    )
    @classmethod
    def reject_mcp_control_chars(cls, value: str) -> str:
        """Reject NUL, newline, and ASCII control characters across MCP connection fields.

        Args:
            value: Raw field text supplied by the Console client.
        Return:
            Original validated string free of control characters.
        """
        cleaned = reject_control_chars(value=value, allow_newlines=False, label="MCP field")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            raise ValueError("MCP connection fields must not contain ASCII control characters")
        return cleaned


class ClientSkillItem(StrictSchemaModel):
    """One discovered skill entry from Codex or Antigravity skill directories."""

    id: Annotated[str, Field(description="Skill identifier slug (directory name).")]
    name: Annotated[str, Field(description="Skill display name from frontmatter or slug.")]
    client: Annotated[str, Field(description="Owner client: codex or antigravity.")]
    description: Annotated[str, Field(description="Skill description from SKILL.md frontmatter.")]
    source_path: Annotated[str, Field(description="Absolute path to SKILL.md.")]


class SkillPackageItem(StrictSchemaModel):
    """Named bundle of skills usable as a single macro trigger."""

    package_id: Annotated[
        str, Field(description="Trigger slug without leading $, e.g. code_core_skills.")
    ]
    display_name: Annotated[str, Field(description="Human-readable package title.")]
    description: Annotated[str, Field(description="Purpose of this bundled skill package.")]
    skill_ids: Annotated[list[str], Field(description="Ordered list of member skill identifiers.")]
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]


class SkillPackagesResponse(StrictSchemaModel):
    """List of PostgreSQL-persisted Skill Packages plus Codex & Antigravity skill inventories."""

    packages: Annotated[list[SkillPackageItem], Field(description="Registered skill packages.")]
    storage_db_path: Annotated[
        str,
        Field(description="Redacted SQLAlchemy database URL storing Console Skill Packages."),
    ]
    codex_skills_path: Annotated[
        str, Field(description="Source root path for Codex skills (~/.codex/skills).")
    ]
    antigravity_skills_path: Annotated[
        str, Field(description="Source root paths for Antigravity skills.")
    ]
    codex_skills: Annotated[list[ClientSkillItem], Field(description="Discovered Codex skills.")]
    antigravity_skills: Annotated[
        list[ClientSkillItem], Field(description="Discovered Antigravity skills.")
    ]


class UpsertSkillPackageRequest(StrictSchemaModel):
    """Create or update a named Skill Package."""

    package_id: Annotated[
        str, Field(description="Slug used after $, e.g. code_core_skills.", min_length=1)
    ]
    display_name: Annotated[str, Field(description="Package title.", min_length=1)]
    description: Annotated[str, Field(description="Package description.")]
    skill_ids: Annotated[list[str], Field(description="Included skill identifiers.")]


class ConsoleItemMeta(StrictSchemaModel):
    """Persisted rename, favorite, deletion, parent, and mode metadata for a console item."""

    item_kind: Annotated[
        str,
        Field(description="Item category: thread, dag, or workspace."),
    ]
    item_id: Annotated[str, Field(description="Target threadId, dagRunId/goalId, or workspaceId.")]
    workspace_id: Annotated[str | None, Field(description="Optional workspace ID.")]
    custom_title: Annotated[str | None, Field(description="User-edited title override.")]
    is_favorite: Annotated[bool, Field(description="Whether pinned as a favorite.")]
    is_deleted: Annotated[bool, Field(description="Whether hidden/deleted by user.")]
    parent_item_id: Annotated[
        str | None,
        Field(description="Optional parent discussion session ID or parent thread ID."),
    ]
    execution_mode: Annotated[
        str | None,
        Field(description="Optional execution mode: dag or chat."),
    ]
    updated_at_ms: Annotated[int, Field(description="Last update epoch ms.", ge=0)]


class ConsoleItemMetaListResponse(StrictSchemaModel):
    """All persisted rename, favorite, and deletion records."""

    items: Annotated[list[ConsoleItemMeta], Field(description="Persisted item metadata rows.")]


class UpsertConsoleItemMetaRequest(ConsoleInputModel):
    """Create or update rename, favorite, deletion, parent, or mode metadata for one item."""

    item_kind: Annotated[
        str,
        Field(
            description="Item category: thread, dag, or workspace.",
            min_length=1,
            max_length=32,
        ),
    ]
    item_id: Annotated[str, Field(description="Target item ID.", min_length=1, max_length=200)]
    workspace_id: Annotated[
        str | None, Field(description="Optional workspace ID.", max_length=160)
    ] = None
    custom_title: Annotated[
        str | None, Field(description="Optional custom title override.", max_length=240)
    ] = None
    is_favorite: Annotated[bool | None, Field(description="Optional favorite flag.")] = None
    is_deleted: Annotated[bool | None, Field(description="Optional soft-delete flag.")] = None
    parent_item_id: Annotated[
        str | None, Field(description="Optional parent item ID.", max_length=200)
    ] = None
    execution_mode: Annotated[
        str | None,
        Field(description="Optional execution mode (dag, chat).", max_length=32),
    ] = None


class ConsoleProjectItem(StrictSchemaModel):
    """One persisted user-registered local project folder."""

    project_id: Annotated[str, Field(description="Stable non-nil UUID identifier for the project.")]
    workspace_id: Annotated[
        str,
        Field(
            description=(
                "Orchestration workspace of the project: its adopted workspace id, else project_id."
            ),
            min_length=1,
        ),
    ]
    display_name: Annotated[str, Field(description="Human-readable project name.")]
    host_path: Annotated[str, Field(description="Normalized absolute local project folder path.")]
    created_at_ms: Annotated[int, Field(description="Creation epoch milliseconds.", ge=0)]
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]


class ConsoleProjectsResponse(StrictSchemaModel):
    """Persisted local Console projects ordered by most recently updated."""

    projects: Annotated[
        list[ConsoleProjectItem],
        Field(description="Persisted local projects registered in the Console."),
    ]


class UpsertConsoleProjectRequest(ConsoleInputModel):
    """Create or update a persisted local project folder registration."""

    project_id: Annotated[
        str | None,
        Field(description="Optional existing project UUID.", max_length=128),
    ] = None
    display_name: Annotated[
        str,
        Field(description="Human-readable project display name.", min_length=1, max_length=200),
    ]
    host_path: Annotated[
        str,
        Field(
            description="Absolute local filesystem path to the project directory.",
            min_length=1,
            max_length=1024,
        ),
    ]

    @field_validator("project_id")
    @classmethod
    def validate_project_id(cls, value: str | None) -> str | None:
        """Ensure optional project_id is a valid non-nil lowercase UUID string.

        Args:
            value: Optional project UUID supplied by the client.
        Return:
            Normalized lowercase UUID string, or None when omitted.
        Raises:
            ValueError: Supplied string is not a valid non-nil UUID.
        """
        cleaned = "" if value is None else value.strip()
        if not cleaned:
            return None
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=cleaned))
        result = str(parsed)
        return result

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        """Trim and require a non-empty project display name.

        Args:
            value: Raw display name.
        Return:
            Trimmed display name.
        Raises:
            ValueError: Name is blank or contains control characters.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="display_name")
        result = reject_control_chars(value=cleaned, allow_newlines=False, label="display_name")
        return result

    @field_validator("host_path")
    @classmethod
    def validate_host_path(cls, value: str) -> str:
        """Ensure host_path is a clean absolute filesystem path.

        Args:
            value: Raw local folder path.
        Return:
            Normalized absolute path string.
        Raises:
            ValueError: Path contains control characters or is not absolute.
        """
        cleaned = require_clean_absolute_path(value=value, label="host_path")
        if ".." in Path(cleaned).parts:
            raise ValueError("host_path must not contain '..' traversal segments")
        trimmed = cleaned.rstrip("/\\")
        result = trimmed if trimmed else cleaned[:1]
        return result


class ExpectedConsoleProjectDeleteTarget(StrictSchemaModel):
    """Exact persisted Console project identity required by guarded batch deletion."""

    project_id: Annotated[
        str,
        Field(
            description="Exact registered Console project identifier.", min_length=1, max_length=128
        ),
    ]
    workspace_id: Annotated[
        str,
        Field(
            description="Exact currently resolved workspace identifier.",
            min_length=1,
            max_length=128,
        ),
    ]
    display_name: Annotated[
        str,
        Field(description="Exact registered project display name.", min_length=1, max_length=255),
    ]
    host_path: Annotated[
        str,
        Field(description="Exact registered project host path.", min_length=1, max_length=1024),
    ]

    @field_validator("project_id", "workspace_id", "display_name", "host_path")
    @classmethod
    def validate_snapshot_value(cls, value: str) -> str:
        """Reject blank, padded, or control-containing snapshot values without normalization.

        Args:
            value: One exact field from the expected project snapshot.
        Return:
            The unchanged validated snapshot value.
        """
        if not value or value != value.strip():
            raise ValueError("expected_project values must be non-blank and exactly trimmed")
        result = reject_control_chars(
            value=value,
            allow_newlines=False,
            label="expected_project value",
        )
        return result


class BatchDeleteConsoleProjectsRequest(ConsoleInputModel):
    """Batch-delete local Console projects and tombstone workspace IDs."""

    project_ids: Annotated[
        list[str],
        Field(
            description="Ordered list of project or workspace identifiers to delete or hide.",
            min_length=1,
            max_length=256,
        ),
    ]
    expected_project: ExpectedConsoleProjectDeleteTarget | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_guarded_variant_shape(cls, value: JsonValue) -> JsonValue:
        """Validate a present guard without changing the legacy payload shape.

        Args:
            value: Raw JSON-compatible batch-delete request.
        Return:
            The unchanged validated request value.
        """
        if not isinstance(value, dict) or "expected_project" not in value:
            result = value
            return result
        project_ids = value.get("project_ids")
        expected_project = value.get("expected_project")
        expected_project_id = (
            expected_project.get("project_id") if isinstance(expected_project, dict) else None
        )
        if (
            set(value) != {"project_ids", "expected_project"}
            or not isinstance(project_ids, list)
            or len(project_ids) != 1
            or not isinstance(expected_project, dict)
            or not isinstance(expected_project_id, str)
            or not isinstance(project_ids[0], str)
            or project_ids[0] != expected_project_id
        ):
            raise ValueError(
                "Guarded batch deletion requires one exact project id and expected_project object"
            )
        result = value
        return result

    @field_validator("project_ids")
    @classmethod
    def validate_project_ids(cls, value: list[str]) -> list[str]:
        """Normalize, validate, and deduplicate requested project or workspace IDs.

        Args:
            value: Raw list of project or workspace IDs.
        Return:
            Order-preserving deduplicated list of validated identifier strings.
        Raises:
            ValueError: Any entry is blank, too long, or contains control characters.
        """
        seen: set[str] = set()
        normalized: list[str] = []
        for raw_id in value:
            cleaned = reject_control_chars(
                value=require_non_blank_str(value=raw_id.strip(), label="project_ids[]"),
                allow_newlines=False,
                label="project_ids[]",
            )
            if len(cleaned) > 200:
                msg = "project_ids[] entry exceeds 200 characters"
                raise ValueError(msg)
            if cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
        return normalized


class BatchDeleteConsoleProjectsResponse(StrictSchemaModel):
    """Remaining persisted Console projects and currently hidden workspace IDs."""

    projects: Annotated[
        list[ConsoleProjectItem],
        Field(description="Remaining persisted local projects registered in the Console."),
    ]
    hidden_workspace_ids: Annotated[
        list[str],
        Field(description="Workspace identifiers marked deleted in Console metadata."),
    ]


class EnsureConsoleProjectScopeResponse(StrictSchemaModel):
    """Resolved Forge Location/Workspace and active Orchestration scope for a Console project."""

    project_id: Annotated[
        str,
        Field(alias="projectId", description="Persisted Console project UUID.", min_length=1),
    ]
    workspace_id: Annotated[
        str,
        Field(alias="workspaceId", description="Registered Forge Workspace UUID.", min_length=1),
    ]
    display_name: Annotated[
        str,
        Field(
            alias="displayName", description="Display name of the Console project.", min_length=1
        ),
    ]
    host_path: Annotated[
        str,
        Field(
            alias="hostPath",
            description="Canonical non-symlink absolute directory path.",
            min_length=1,
        ),
    ]
    location_id: Annotated[
        str,
        Field(alias="locationId", description="Registered Forge Location UUID.", min_length=1),
    ]
    location_revision: Annotated[
        int,
        Field(alias="locationRevision", description="Registered Forge Location revision.", ge=1),
    ]
    workspace_revision: Annotated[
        int,
        Field(alias="workspaceRevision", description="Registered Forge Workspace revision.", ge=1),
    ]
    locator: Annotated[
        str, Field(description="Canonical Forge hf1 workspace locator.", min_length=1)
    ]
    scope_revision: Annotated[
        int,
        Field(
            alias="scopeRevision",
            description="Active Orchestration Workspace scope revision.",
            ge=1,
        ),
    ]
    generation: Annotated[
        int,
        Field(description="Monotonic Orchestration Workspace scope generation.", ge=1),
    ]
    active: Annotated[
        bool,
        Field(description="Whether the Orchestration Workspace scope is currently active."),
    ]
