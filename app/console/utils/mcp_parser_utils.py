"""Path resolution, schema description extraction, and catalog helpers for MCP discovery."""

import os
import sys
from pathlib import Path

from app.console.schema.hub.console_hub_schema import McpCatalogTemplate, McpConnectionItem
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    first_non_empty_str,
    optional_non_empty_str,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleHubBudgetEnum,
    McpAuthKindEnum,
    McpTransportKindEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import is_regular_non_symlink_file, read_bounded_utf8_text

_MCP_FILE_MAX_BYTES = 1_048_576


def codex_config_path() -> Path:
    """Resolve the user's Codex config.toml path.

    Args:
        None.
    Return:
        Path to ~/.codex/config.toml.
    """
    result = Path.home() / ".codex" / "config.toml"
    return result


def claude_code_config_path() -> Path:
    """Resolve the user's Claude Code CLI ~/.claude.json path.

    Args:
        None.
    Return:
        Path to ~/.claude.json.
    """
    result = Path.home() / ".claude.json"
    return result


def claude_desktop_config_path() -> Path:
    """Resolve the user's platform-specific Claude Desktop claude_desktop_config.json path.

    Args:
        None.
    Return:
        Path to Claude Desktop's MCP configuration file for macOS, Windows, or Linux.
    """
    if sys.platform == "darwin":
        result = (
            Path.home()
            / "Library"
            / "Application Support"
            / "Claude"
            / "claude_desktop_config.json"
        )
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base_dir = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        result = base_dir / "Claude" / "claude_desktop_config.json"
    else:
        result = Path.home() / ".config" / "Claude" / "claude_desktop_config.json"
    return result


def gemini_cli_settings_path() -> Path:
    """Resolve the user's Gemini CLI ~/.gemini/settings.json path.

    Args:
        None.
    Return:
        Path to ~/.gemini/settings.json.
    """
    result = Path.home() / ".gemini" / "settings.json"
    return result


def antigravity_config_path() -> Path:
    """Resolve the user's Antigravity mcp_config.json path.

    Args:
        None.
    Return:
        Path to ~/.gemini/antigravity/mcp_config.json.
    """
    result = Path.home() / ".gemini" / "antigravity" / "mcp_config.json"
    return result


def antigravity_plugins_root() -> Path:
    """Resolve the user's Antigravity installed plugins directory.

    Args:
        None.
    Return:
        Path to ~/.gemini/config/plugins.
    """
    result = Path.home() / ".gemini" / "config" / "plugins"
    return result


def antigravity_mcp_schemas_root() -> Path:
    """Resolve the user's Antigravity MCP tool schema directory.

    Args:
        None.
    Return:
        Path to ~/.gemini/antigravity/mcp.
    """
    result = Path.home() / ".gemini" / "antigravity" / "mcp"
    return result


def read_plugin_manifest_meta(*, plugin_dir: Path) -> tuple[str | None, str | None]:
    """Read displayName and description from a plugin.json manifest if present.

    Args:
        plugin_dir: Plugin root directory.
    Return:
        Tuple of (display_name, description).
    """
    manifest_file = plugin_dir / "plugin.json"
    raw_text = read_bounded_utf8_text(
        path=manifest_file,
        max_bytes=_MCP_FILE_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        empty: tuple[str | None, str | None] = (None, None)
        return empty
    try:
        decoded = decode_json(payload=raw_text.encode("utf-8"))
    except ValueError:
        empty = (None, None)
        return empty
    obj = as_json_object(value=decoded)
    if obj is None:
        empty = (None, None)
        return empty
    display_name = first_non_empty_str(values=(obj.get("displayName"), obj.get("name")))
    description = optional_non_empty_str(value=obj.get("description"))
    result = (display_name, description)
    return result


def canonical_schema_server_id(*, dir_name: str) -> str:
    """Collapse duplicated plugin_plugin schema directory names into their canonical server ID.

    Args:
        dir_name: Directory name under ~/.gemini/antigravity/mcp.
    Return:
        Canonical MCP server identifier.
    """
    if "_" in dir_name:
        left, _, right = dir_name.partition("_")
        if left and left == right:
            return left
    return dir_name


def find_matching_schema_dir(*, server_id: str) -> Path | None:
    """Locate an Antigravity MCP schema directory matching server_id.

    Args:
        server_id: MCP server identifier.
    Return:
        Matching directory Path if found, else None.
    """
    schemas_root = antigravity_mcp_schemas_root()
    if not schemas_root.is_dir():
        return None
    target_lower = server_id.lower()
    duplicated_lower = f"{target_lower}_{target_lower}"
    try:
        children: list[Path] = sorted(schemas_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return None
    for child in children:
        if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
            continue
        if child.name.lower() in (target_lower, duplicated_lower):
            return child
    return None


def read_schema_dir_description(*, schema_dir: Path) -> str | None:
    """Derive a human-readable description from an MCP schema directory's files.

    Args:
        schema_dir: Directory containing instructions.md or tool schema *.json files.
    Return:
        Derived description string or None.
    """
    if not schema_dir.is_dir() or schema_dir.is_symlink():
        return None
    instructions_md = schema_dir / "instructions.md"
    raw_instructions = read_bounded_utf8_text(
        path=instructions_md,
        max_bytes=_MCP_FILE_MAX_BYTES,
        allow_symlinks=False,
        replace_errors=True,
    )
    if raw_instructions is not None:
        for line in raw_instructions.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and not stripped.startswith("---"):
                summary = stripped[: int(ConsoleHubBudgetEnum.DESCRIPTION_MAX_CHARS)]
                return summary
    try:
        json_files: list[Path] = sorted(
            p
            for p in schema_dir.iterdir()
            if is_regular_non_symlink_file(path=p) and p.suffix == ".json"
        )
    except OSError:
        return None
    if not json_files:
        return None
    tool_names: list[str] = []
    first_tool_desc: str | None = None
    inspect_limit = int(ConsoleHubBudgetEnum.SCHEMA_INSPECT_MAX_FILES)
    tool_desc_limit = int(ConsoleHubBudgetEnum.TOOL_DESCRIPTION_MAX_CHARS)
    for json_file in json_files[:inspect_limit]:
        raw_text = read_bounded_utf8_text(
            path=json_file,
            max_bytes=_MCP_FILE_MAX_BYTES,
            allow_symlinks=False,
        )
        parsed: JsonValue = None
        if raw_text is not None:
            try:
                parsed = decode_json(payload=raw_text.encode("utf-8"))
            except ValueError:
                parsed = None
        obj = as_json_object(value=parsed)
        if obj is not None:
            tool_name = optional_non_empty_str(value=obj.get("name")) or json_file.stem
            tool_names.append(tool_name)
            if first_tool_desc is None:
                raw_desc = optional_non_empty_str(value=obj.get("description"))
                if raw_desc is not None:
                    first_tool_desc = raw_desc.splitlines()[0][:tool_desc_limit]
        else:
            tool_names.append(json_file.stem)
    total_count = len(json_files)
    preview_count = int(ConsoleHubBudgetEnum.SCHEMA_PREVIEW_TOOL_COUNT)
    preview = ", ".join(tool_names[:preview_count])
    suffix = f" (+{total_count - preview_count} more)" if total_count > preview_count else ""
    if first_tool_desc and total_count <= int(ConsoleHubBudgetEnum.SCHEMA_COMPACT_TOOL_THRESHOLD):
        compact_desc = f"{first_tool_desc} [{preview}]"
        return compact_desc
    summary_desc = f"MCP tools ({total_count}): {preview}{suffix}"
    return summary_desc


def extract_mcp_description(
    *,
    server_id: str,
    entry: JsonObject,
    plugin_dir: Path | None = None,
    schema_dir: Path | None = None,
    transport: str = "",
    endpoint: str = "",
) -> str:
    """Resolve an MCP server description dynamically from config, plugin manifest, or tool schemas.

    Args:
        server_id: MCP server key.
        entry: Parsed configuration dictionary for this server.
        plugin_dir: Optional plugin directory containing plugin.json.
        schema_dir: Optional schema directory under ~/.gemini/antigravity/mcp.
        transport: Transport type string.
        endpoint: Endpoint URL or command string.
    Return:
        Dynamically extracted description string.
    """
    raw_desc = optional_non_empty_str(value=entry.get("description"))
    if raw_desc is not None:
        return raw_desc

    if plugin_dir is not None:
        _, plugin_desc = read_plugin_manifest_meta(plugin_dir=plugin_dir)
        if plugin_desc:
            return plugin_desc

    candidate_plugin_dir = antigravity_plugins_root() / server_id
    if candidate_plugin_dir.is_dir() and not candidate_plugin_dir.is_symlink():
        _, plugin_desc = read_plugin_manifest_meta(plugin_dir=candidate_plugin_dir)
        if plugin_desc:
            return plugin_desc

    resolved_schema_dir = schema_dir or find_matching_schema_dir(server_id=server_id)
    if resolved_schema_dir is not None:
        schema_desc = read_schema_dir_description(schema_dir=resolved_schema_dir)
        if schema_desc:
            return schema_desc

    if transport and endpoint:
        transport_label = f"{transport.upper()} · {endpoint}"
        return transport_label
    fallback = f"MCP ({server_id})"
    return fallback


def parse_mcp_transport_and_endpoint(
    *,
    entry: JsonObject,
    fallback_endpoint: str,
    fallback_transport: str = McpTransportKindEnum.STDIO.value,
) -> tuple[str, str]:
    """Extract transport and endpoint dynamically from a raw MCP config entry.

    Args:
        entry: Raw MCP server configuration dictionary.
        fallback_endpoint: Fallback endpoint when neither url nor command is set.
        fallback_transport: Fallback transport when neither url nor command is set.
    Return:
        Tuple of (transport, endpoint).
    """
    url_val = first_non_empty_str(values=(entry.get("url"), entry.get("serverUrl")))
    if url_val is not None:
        return (McpTransportKindEnum.HTTP.value, url_val)
    cmd_val = optional_non_empty_str(value=entry.get("command"))
    if cmd_val is not None:
        args_val = as_json_array(value=entry.get("args"))
        arg_parts: list[str] = []
        if args_val is not None:
            for arg_item in args_val:
                cleaned_arg = optional_non_empty_str(value=arg_item)
                if cleaned_arg is not None:
                    arg_parts.append(cleaned_arg)
        args_str = " ".join(arg_parts)
        return (McpTransportKindEnum.STDIO.value, f"{cmd_val} {args_str}".strip())
    return (fallback_transport, fallback_endpoint)


def build_mcp_catalog(
    *,
    codex_items: list[McpConnectionItem],
    agy_items: list[McpConnectionItem],
) -> list[McpCatalogTemplate]:
    """Build the MCP catalog dynamically from discovered Codex and Antigravity servers.

    Args:
        codex_items: Discovered Codex MCP servers.
        agy_items: Discovered Antigravity MCP servers.
    Return:
        List of McpCatalogTemplate entries derived from actual configurations.
    """
    codex_by_lower = {item.id.lower(): item for item in codex_items}
    agy_by_lower = {item.id.lower(): item for item in agy_items}
    ordered_keys: list[str] = []
    for item in [*codex_items, *agy_items]:
        lowered = item.id.lower()
        if lowered not in ordered_keys:
            ordered_keys.append(lowered)

    result: list[McpCatalogTemplate] = []
    for key in ordered_keys:
        codex_item = codex_by_lower.get(key)
        agy_item = agy_by_lower.get(key)
        primary = codex_item or agy_item
        if primary is None:
            continue
        description = (
            primary.description
            if primary.description
            else (agy_item.description if agy_item is not None else "")
        )
        auth_kind = (
            McpAuthKindEnum.HTTP.value
            if primary.transport == McpTransportKindEnum.HTTP.value
            else McpAuthKindEnum.NONE.value
        )
        result.append(
            McpCatalogTemplate(
                id=primary.id,
                name=primary.name,
                description=description,
                transport=primary.transport,
                endpoint=primary.endpoint,
                auth_kind=auth_kind,
                connected_codex=(codex_item is not None and codex_item.enabled),
                connected_antigravity=(agy_item is not None and agy_item.enabled),
            )
        )
    return result
