"""Raw config file readers, workspace affinity matching, and candidate builders for MCP discovery."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    resolve_stdio_command_path,
)
from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.schema.mcp_registry.console_mcp_discovery_schema import (
    DiscoveredMcpCandidateItem,
)
from app.console.schema.mcp_registry.console_mcp_registry_validators import (
    ENV_KEY_PATTERN,
    validate_mcp_server_payload,
)
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    first_non_empty_str,
    optional_non_empty_str,
)
from app.console.utils.mcp_parser_utils import extract_mcp_description
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    FORBIDDEN_MCP_ENV_KEYS,
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpDiscoverySourceEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import decode_json
from app.shared.types.wire_scalar_types import parse_wire_uuid, require_non_nil_uuid
from app.shared.utils.file_safety import read_bounded_utf8_text

_MCP_CONFIG_MAX_BYTES = 1_048_576
_CORE_PLATFORM_TOKENS: tuple[str, ...] = (
    "heterarchy",
    "herterarchy",
    "alexandria",
    "heterarchyalexandria",
)
_READ_ONLY_BUILTIN_SLUGS: tuple[str, ...] = (
    "heterarchy",
    "alexandria",
    "heterarchy-alexandria",
    "codegraph",
    "headroom",
    "openaideveloperdocs",
)
_WRITE_CAPABLE_HINT_TOKENS: tuple[str, ...] = (
    "bash",
    "browser",
    "chrome-devtools",
    "computer-use",
    "fast",
    "filesystem",
    "git",
    "github",
    "node_repl",
    "playwright",
    "postgres",
    "shell",
    "sqlite",
    "terminal",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceAffinityTarget:
    """Normalized non-core workspace entry used to match global MCPs to domain workspaces."""

    workspace_id: str
    tokens: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectScanRoot:
    """Validated Console project directory scanned for workspace-local MCP config files."""

    workspace_id: str
    host_path: str
    display_name: str


def _alnum_token(*, raw_value: str) -> str:
    """Fold text to lowercase ASCII alphanumeric tokens for workspace affinity matching."""
    result = re.sub(r"[^a-z0-9]+", "", raw_value.lower())
    return result


def normalize_candidate_slug(*, raw_key: str) -> str:
    """Normalize an external MCP server key into a valid lowercase catalog slug."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw_key.strip().lower()).strip("-_")
    return slug[: int(ConsoleMcpRegistryBudgetEnum.MAX_SERVER_ID_CHARS)]


def _sanitize_single_line(*, raw_value: str, limit: int) -> str:
    """Strip ASCII control characters and newlines and bound text length cleanly."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", raw_value).strip()
    return cleaned[:limit]


def _extract_redacted_env_keys(*, entry: JsonObject) -> list[str]:
    """Extract only safe uppercase environment variable names without exposing secret values."""
    raw_candidates: list[str] = []
    env_obj = as_json_object(value=entry.get("env"))
    if env_obj is not None:
        raw_candidates.extend(key for key in env_obj if isinstance(key, str))
    env_vars_arr = as_json_array(value=entry.get("env_vars"))
    if env_vars_arr is not None:
        raw_candidates.extend(item for item in env_vars_arr if isinstance(item, str))
    seen: set[str] = set()
    keys: list[str] = []
    max_keys = int(ConsoleMcpRegistryBudgetEnum.MAX_ENV_KEYS)
    for key in raw_candidates:
        if len(keys) >= max_keys:
            break
        if key in seen or key in FORBIDDEN_MCP_ENV_KEYS or ENV_KEY_PATTERN.fullmatch(key) is None:
            continue
        seen.add(key)
        keys.append(key)
    return keys


def _suggest_access_class(*, server_id: str) -> McpAccessClassEnum:
    """Infer conservative default accessClass for a discovered MCP server candidate."""
    if server_id in _READ_ONLY_BUILTIN_SLUGS:
        return McpAccessClassEnum.READ_ONLY
    if any(hint in server_id for hint in _WRITE_CAPABLE_HINT_TOKENS):
        return McpAccessClassEnum.WRITE_CAPABLE
    return McpAccessClassEnum.READ_ONLY


def build_affinity_targets(
    *, projects: list[ProjectScanRoot]
) -> tuple[WorkspaceAffinityTarget, ...]:
    """Build non-core workspace affinity targets from registered Console projects."""
    targets: list[WorkspaceAffinityTarget] = []
    for project in projects:
        raw_tokens = (
            _alnum_token(raw_value=project.display_name),
            _alnum_token(raw_value=Path(project.host_path).name),
        )
        tokens = tuple(
            dict.fromkeys(
                token
                for token in raw_tokens
                if len(token) >= 4 and token not in _CORE_PLATFORM_TOKENS
            )
        )
        if tokens:
            targets.append(
                WorkspaceAffinityTarget(workspace_id=project.workspace_id, tokens=tokens)
            )
    return tuple(targets)


def _resolve_smart_workspace_affinity(
    *,
    server_id: str,
    url: str | None,
    affinity_targets: tuple[WorkspaceAffinityTarget, ...],
) -> tuple[McpScopeEnum, list[str]]:
    """Infer workspace scope when a global CLI MCP server matches a non-core project token."""
    server_token = _alnum_token(raw_value=server_id)
    if not server_token or server_token in _CORE_PLATFORM_TOKENS:
        return (McpScopeEnum.GLOBAL, [])
    parsed_host = urlsplit(url).hostname or "" if url is not None else ""
    host_token = _alnum_token(raw_value=parsed_host)
    exact_matches: list[str] = []
    partial_matches: list[str] = []
    for target in affinity_targets:
        if any(token == server_token for token in target.tokens):
            if target.workspace_id not in exact_matches:
                exact_matches.append(target.workspace_id)
        elif any(
            token in server_token or (host_token and token in host_token) for token in target.tokens
        ):
            if target.workspace_id not in partial_matches:
                partial_matches.append(target.workspace_id)
    matched = exact_matches or partial_matches
    if matched:
        return (
            McpScopeEnum.WORKSPACE,
            matched[: int(ConsoleMcpRegistryBudgetEnum.MAX_WORKSPACE_IDS)],
        )
    return (McpScopeEnum.GLOBAL, [])


def _expand_plugin_root_token(*, raw_text: str, plugin_dir: Path | None) -> str:
    """Substitute ``${PLUGIN_ROOT}`` inside plugin-owned mcp_config.json entries."""
    if plugin_dir is None or "${PLUGIN_ROOT}" not in raw_text:
        return raw_text
    return raw_text.replace("${PLUGIN_ROOT}", str(plugin_dir))


def build_candidate_from_entry(
    *,
    raw_key: str,
    entry: JsonObject,
    source: McpDiscoverySourceEnum,
    source_path: Path,
    registered_ids: set[str],
    excluded_build_root: str | None,
    affinity_targets: tuple[WorkspaceAffinityTarget, ...],
    explicit_workspace_id: str | None,
    plugin_dir: Path | None,
    manifest_name: str | None,
) -> DiscoveredMcpCandidateItem | None:
    """Parse, normalize, redact, and validate one raw MCP entry into a discovery candidate."""
    slug = normalize_candidate_slug(raw_key=raw_key)
    if not slug:
        return None
    raw_url = first_non_empty_str(
        values=(entry.get("url"), entry.get("serverUrl"), entry.get("httpUrl"))
    )
    raw_cmd = optional_non_empty_str(value=entry.get("command"))
    if raw_url is None and raw_cmd is None:
        return None

    if raw_url is not None:
        transport = McpRegistryTransportEnum.STREAMABLE_HTTP
        command: str | None = None
        args: list[str] = []
        url: str | None = raw_url.strip()
    else:
        transport = McpRegistryTransportEnum.STDIO
        expanded_cmd = _expand_plugin_root_token(raw_text=raw_cmd or "", plugin_dir=plugin_dir)
        command = resolve_stdio_command_path(
            command=expanded_cmd,
            extra_excluded_root=excluded_build_root,
        )
        args_arr = as_json_array(value=entry.get("args"))
        max_args = int(ConsoleMcpRegistryBudgetEnum.MAX_ARGS)
        args = [
            _expand_plugin_root_token(raw_text=item, plugin_dir=plugin_dir)
            for item in (args_arr[:max_args] if args_arr is not None else [])
            if isinstance(item, str)
        ]
        url = None

    raw_display = (
        first_non_empty_str(values=(entry.get("name"), entry.get("displayName")))
        or manifest_name
        or raw_key.strip()
        or slug
    )
    display_name = (
        _sanitize_single_line(
            raw_value=raw_display,
            limit=int(ConsoleMcpRegistryBudgetEnum.MAX_DISPLAY_NAME_CHARS),
        )
        or slug
    )
    raw_desc = extract_mcp_description(
        server_id=raw_key,
        entry=entry,
        plugin_dir=plugin_dir,
        transport=transport.value,
        endpoint=url or (f"{command} {' '.join(args)}".strip() if command else ""),
    )
    description = _sanitize_single_line(
        raw_value=raw_desc,
        limit=int(ConsoleMcpRegistryBudgetEnum.MAX_DESCRIPTION_CHARS),
    )
    env_keys = _extract_redacted_env_keys(entry=entry)

    if explicit_workspace_id is not None:
        suggested_scope = McpScopeEnum.WORKSPACE
        suggested_workspace_ids = [explicit_workspace_id]
    else:
        suggested_scope, suggested_workspace_ids = _resolve_smart_workspace_affinity(
            server_id=slug,
            url=url,
            affinity_targets=affinity_targets,
        )

    importable = True
    unimportable_reason: str | None = None
    try:
        validate_mcp_server_payload(
            server_id=slug,
            display_name=display_name,
            transport=transport,
            command=command,
            args=args,
            url=url,
            env_keys=env_keys,
            scope=suggested_scope,
            workspace_ids=suggested_workspace_ids,
            description=description,
        )
    except ValueError as error:
        importable = False
        unimportable_reason = _sanitize_single_line(raw_value=str(error), limit=240)

    result = DiscoveredMcpCandidateItem(
        serverId=slug,
        displayName=display_name,
        source=source,
        sourcePath=str(source_path)[: int(ConsoleMcpRegistryBudgetEnum.MAX_SOURCE_PATH_CHARS)],
        transport=transport,
        command=command,
        args=args,
        url=url,
        envKeys=env_keys,
        suggestedAccessClass=_suggest_access_class(server_id=slug),
        suggestedScope=suggested_scope,
        suggestedWorkspaceIds=suggested_workspace_ids,
        description=description,
        alreadyRegistered=(slug in registered_ids),
        importable=importable,
        unimportableReason=unimportable_reason,
    )
    return result


def read_toml_mcp_table(*, cfg_path: Path) -> JsonObject | None:
    """Safely read and parse ``[mcp_servers]`` from a TOML file without following symlinks."""
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        return None
    try:
        parsed = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError:
        return None
    return as_json_object(value=parsed.get("mcp_servers"))


def read_json_mcp_table(*, cfg_path: Path) -> JsonObject | None:
    """Safely read and parse ``mcpServers`` from a JSON file without following symlinks."""
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        return None
    try:
        decoded = decode_json(payload=raw_text.encode("utf-8"))
    except ValueError:
        return None
    root = as_json_object(value=decoded)
    if root is None:
        return None
    return as_json_object(value=root.get("mcpServers")) or as_json_object(
        value=root.get("mcp_servers")
    )


def read_claude_project_mcp_tables(*, cfg_path: Path) -> dict[str, JsonObject]:
    """Safely read per-project ``mcpServers`` maps from Claude Code ``~/.claude.json``.

    Args:
        cfg_path: Path to Claude Code's ``~/.claude.json`` configuration file.
    Return:
        Mapping of both raw and resolved project directory keys to their ``mcpServers`` table.
    """
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        return {}
    try:
        decoded = decode_json(payload=raw_text.encode("utf-8"))
    except ValueError:
        return {}
    root = as_json_object(value=decoded)
    projects = as_json_object(value=root.get("projects")) if root is not None else None
    if projects is None:
        return {}
    tables: dict[str, JsonObject] = {}
    for proj_key, raw_proj in projects.items():
        proj_obj = as_json_object(value=raw_proj)
        if proj_obj is None:
            continue
        mcp_table = as_json_object(value=proj_obj.get("mcpServers")) or as_json_object(
            value=proj_obj.get("mcp_servers")
        )
        if mcp_table is None or not mcp_table:
            continue
        tables[proj_key] = mcp_table
        try:
            resolved_key = str(Path(proj_key).resolve(strict=False))
        except OSError, RuntimeError:
            resolved_key = proj_key
        if resolved_key not in tables:
            tables[resolved_key] = mcp_table
    return tables


def load_project_scan_roots(*, rows: list[ConsoleProjectORM]) -> list[ProjectScanRoot]:
    """Validate and project ConsoleProjectORM rows into immutable ProjectScanRoot descriptors."""
    roots: list[ProjectScanRoot] = []
    for row in rows:
        raw_ws = (row.adopted_workspace_id or row.project_id).strip()
        try:
            parsed_ws = require_non_nil_uuid(value=parse_wire_uuid(value=raw_ws))
        except ValueError:
            continue
        roots.append(
            ProjectScanRoot(
                workspace_id=str(parsed_ws),
                host_path=row.host_path,
                display_name=row.display_name,
            )
        )
    return roots
