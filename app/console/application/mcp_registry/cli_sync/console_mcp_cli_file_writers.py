"""Atomic private file writers for Codex, Claude, and Gemini CLI MCP configurations."""

import json
import os
from pathlib import Path
from uuid import uuid4

from app.console.application.mcp_registry.cli_sync.console_mcp_cli_toml_utils import (
    remove_codex_mcp_server_section,
    upsert_codex_mcp_server_section,
)
from app.console.application.mcp_registry.console_mcp_discovery_parsers import (
    normalize_candidate_slug,
)
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.console.utils.json_field_utils import as_json_object
from app.console.utils.mcp_parser_utils import (
    antigravity_config_path,
    claude_code_config_path,
    codex_config_path,
    gemini_cli_settings_path,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpCliEngineTargetEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import read_bounded_utf8_text

_CLI_CONFIG_MAX_BYTES = 1_048_576


def write_text_atomic_private(*, target_path: Path, content: str) -> None:
    """Atomically persist UTF-8 text to a non-symlink file with strict 0o600 permissions.

    Args:
        target_path: Destination host CLI configuration path.
        content: Complete UTF-8 text content to persist.
    Return:
        None.
    """
    if target_path.is_symlink():
        raise console_bad_request_error(
            message="MCP configuration target must not be a symbolic link"
        )
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.parent / f".{target_path.name}.{uuid4().hex[:8]}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target_path)
        os.chmod(target_path, 0o600)
    except OSError:
        temp_path.unlink(missing_ok=True)
        raise


def normalize_host_path_variants(*, host_path: str) -> tuple[str, ...]:
    """Return both raw and resolved string forms of one host directory path.

    Args:
        host_path: Raw filesystem directory path stored on a project binding.
    Return:
        Deduplicated tuple of raw and resolved path strings.
    """
    raw = str(Path(host_path))
    try:
        resolved = str(Path(host_path).resolve(strict=False))
    except OSError, RuntimeError:
        resolved = raw
    variants = tuple(dict.fromkeys((host_path, raw, resolved)))
    return variants


def matching_mcp_table_keys(*, table: JsonObject, server_id: str) -> list[str]:
    """Find keys in one MCP server table matching canonical ``server_id``.

    Args:
        table: Parsed ``mcp_servers`` or ``mcpServers`` dictionary.
        server_id: Canonical lowercase server identifier slug.
    Return:
        List of matching raw dictionary keys.
    """
    matches = [
        key
        for key in table
        if key == server_id or normalize_candidate_slug(raw_key=key) == server_id
    ]
    return matches


def _read_existing_json_root(*, cfg_path: Path, label: str) -> tuple[JsonObject, bool]:
    """Read an existing JSON config file safely without following symlinks.

    Args:
        cfg_path: Target JSON configuration path.
        label: Human-readable config label used in malformed-JSON error messages.
    Return:
        Tuple ``(root_object, existed)`` where ``root_object`` is ``{}`` when absent.
    """
    if cfg_path.is_symlink():
        raise console_bad_request_error(message=f"{label} target must not be a symbolic link")
    if not cfg_path.exists():
        return ({}, False)
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_CLI_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        raise console_bad_request_error(
            message=f"{label} could not be read safely (too large or unreadable)"
        )
    if not raw_text.strip():
        return ({}, True)
    try:
        decoded = decode_json(payload=raw_text.encode("utf-8"))
    except ValueError as error:
        raise console_bad_request_error(
            message=f"Existing {label} is not valid JSON: {error}"
        ) from error
    root = as_json_object(value=decoded)
    if root is None:
        raise console_bad_request_error(message=f"Existing {label} root must be a JSON object")
    return (dict(root), True)


def _preserve_env_and_headers(*, entry: JsonObject, prior: JsonObject | None) -> JsonObject:
    """Copy existing ``env`` and ``headers`` sub-objects from ``prior`` onto ``entry``.

    Args:
        entry: Newly constructed CLI MCP entry dictionary.
        prior: Previously stored CLI entry dictionary, or None.
    Return:
        Updated entry dictionary with preserved ``env`` and ``headers`` mappings.
    """
    if prior is None:
        return entry
    prior_env = as_json_object(value=prior.get("env"))
    if prior_env is not None:
        entry["env"] = dict(prior_env)
    prior_headers = as_json_object(value=prior.get("headers"))
    if prior_headers is not None:
        entry["headers"] = dict(prior_headers)
    return entry


def _build_json_cli_entry(
    *,
    server: ConsoleMcpServerItem,
    prior: JsonObject | None,
    include_claude_type: bool,
) -> JsonObject:
    """Build one Claude or Gemini/Antigravity ``mcpServers`` JSON object preserving secrets.

    Args:
        server: Persisted ConsoleMcpServerItem being connected.
        prior: Existing entry in CLI config if present.
        include_claude_type: When True, include Claude Code ``type`` discriminator field.
    Return:
        Serialized JSON object for ``mcpServers[server_id]``.
    """
    if (
        server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and server.url is not None
    ):
        entry: JsonObject = (
            {"type": "http", "url": server.url} if include_claude_type else {"url": server.url}
        )
    elif server.command is not None:
        args_wire: list[JsonValue] = list(server.args)
        entry = (
            {"type": "stdio", "command": server.command, "args": args_wire}
            if include_claude_type
            else {"command": server.command, "args": args_wire}
        )
    else:
        raise console_bad_request_error(
            message=f"MCP server '{server.server_id}' has no valid transport target"
        )
    result = _preserve_env_and_headers(entry=entry, prior=prior)
    return result


def _sync_codex_file(*, server: ConsoleMcpServerItem, connect: bool) -> None:
    """Connect or disconnect one MCP server inside ``~/.codex/config.toml`` atomically.

    Args:
        server: Persisted ConsoleMcpServerItem snapshot.
        connect: True to upsert section, False to remove section.
    Return:
        None.
    """
    cfg_path = codex_config_path()
    if cfg_path.is_symlink():
        raise console_bad_request_error(
            message="Codex config.toml target must not be a symbolic link"
        )
    if not connect and not cfg_path.exists():
        return
    existing_text = ""
    if cfg_path.exists():
        read_text = read_bounded_utf8_text(
            path=cfg_path,
            max_bytes=_CLI_CONFIG_MAX_BYTES,
            allow_symlinks=False,
        )
        if read_text is None:
            raise console_bad_request_error(
                message="Codex config.toml could not be read safely (too large or unreadable)"
            )
        existing_text = read_text
    updated = (
        upsert_codex_mcp_server_section(existing_text=existing_text, server=server)
        if connect
        else remove_codex_mcp_server_section(
            existing_text=existing_text, server_id=server.server_id
        )
    )
    write_text_atomic_private(target_path=cfg_path, content=updated)


def _connect_claude_root(
    *,
    root: JsonObject,
    server: ConsoleMcpServerItem,
    bound_host_paths: tuple[str, ...],
) -> None:
    """Insert or update ``server`` inside root or bound-project ``mcpServers`` of ``~/.claude.json``.

    Args:
        root: Mutable root JSON object loaded from ``~/.claude.json``.
        server: Persisted ConsoleMcpServerItem snapshot.
        bound_host_paths: Bound project host paths when ``server.scope == "workspace"``.
    Return:
        None.
    """
    if server.scope == McpScopeEnum.WORKSPACE.value and bound_host_paths:
        projects_existing = as_json_object(value=root.get("projects"))
        projects_map: JsonObject = dict(projects_existing) if projects_existing is not None else {}
        for host_path in bound_host_paths:
            variants = normalize_host_path_variants(host_path=host_path)
            proj_key = next((v for v in variants if v in projects_map), host_path)
            proj_existing = as_json_object(value=projects_map.get(proj_key))
            proj_obj: JsonObject = dict(proj_existing) if proj_existing is not None else {}
            servers_existing = as_json_object(value=proj_obj.get("mcpServers"))
            servers_map: JsonObject = dict(servers_existing) if servers_existing is not None else {}
            prior = as_json_object(value=servers_map.get(server.server_id))
            servers_map[server.server_id] = _build_json_cli_entry(
                server=server,
                prior=prior,
                include_claude_type=True,
            )
            proj_obj["mcpServers"] = servers_map
            projects_map[proj_key] = proj_obj
        root["projects"] = projects_map
        return
    servers_existing = as_json_object(value=root.get("mcpServers"))
    servers_map = dict(servers_existing) if servers_existing is not None else {}
    prior = as_json_object(value=servers_map.get(server.server_id))
    servers_map[server.server_id] = _build_json_cli_entry(
        server=server,
        prior=prior,
        include_claude_type=True,
    )
    root["mcpServers"] = servers_map


def _disconnect_claude_root(
    *,
    root: JsonObject,
    server_id: str,
    bound_host_paths: tuple[str, ...],
) -> bool:
    """Remove ``server_id`` from root and matching project ``mcpServers`` in ``~/.claude.json``.

    Args:
        root: Mutable root JSON object loaded from ``~/.claude.json``.
        server_id: Canonical MCP server identifier slug to remove.
        bound_host_paths: Bound project host paths restricting project removal when non-empty.
    Return:
        True when at least one key was removed from ``root``.
    """
    changed = False
    root_servers = as_json_object(value=root.get("mcpServers"))
    if root_servers is not None:
        updated_root_servers = dict(root_servers)
        for key in matching_mcp_table_keys(table=updated_root_servers, server_id=server_id):
            updated_root_servers.pop(key, None)
            changed = True
        root["mcpServers"] = updated_root_servers

    projects_existing = as_json_object(value=root.get("projects"))
    if projects_existing is None:
        return changed
    allowed_variants: set[str] = set()
    for hp in bound_host_paths:
        allowed_variants.update(normalize_host_path_variants(host_path=hp))
    updated_projects = dict(projects_existing)
    for proj_key, raw_proj in projects_existing.items():
        if allowed_variants and not (
            set(normalize_host_path_variants(host_path=proj_key)) & allowed_variants
        ):
            continue
        proj_existing = as_json_object(value=raw_proj)
        proj_servers = (
            as_json_object(value=proj_existing.get("mcpServers"))
            if proj_existing is not None
            else None
        )
        if proj_existing is None or proj_servers is None:
            continue
        matches = matching_mcp_table_keys(table=proj_servers, server_id=server_id)
        if not matches:
            continue
        updated_proj_servers = dict(proj_servers)
        for key in matches:
            updated_proj_servers.pop(key, None)
        updated_proj = dict(proj_existing)
        updated_proj["mcpServers"] = updated_proj_servers
        updated_projects[proj_key] = updated_proj
        changed = True
    root["projects"] = updated_projects
    return changed


def _sync_claude_file(
    *,
    server: ConsoleMcpServerItem,
    bound_host_paths: tuple[str, ...],
    connect: bool,
) -> None:
    """Connect or disconnect one MCP server inside ``~/.claude.json`` preserving all other keys.

    Args:
        server: Persisted ConsoleMcpServerItem snapshot.
        bound_host_paths: Bound project host paths when ``server.scope == "workspace"``.
        connect: True to upsert into root or project ``mcpServers``, False to remove.
    Return:
        None.
    """
    cfg_path = claude_code_config_path()
    root, existed = _read_existing_json_root(cfg_path=cfg_path, label="Claude ~/.claude.json")
    if not connect and not existed:
        return
    if connect:
        _connect_claude_root(root=root, server=server, bound_host_paths=bound_host_paths)
    elif not _disconnect_claude_root(
        root=root,
        server_id=server.server_id,
        bound_host_paths=bound_host_paths,
    ):
        return
    serialized = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
    write_text_atomic_private(target_path=cfg_path, content=serialized)


def _sync_single_gemini_json(
    *,
    cfg_path: Path,
    label: str,
    server: ConsoleMcpServerItem,
    connect: bool,
    create_if_missing: bool,
) -> None:
    """Upsert or remove ``mcpServers[server_id]`` in one Gemini/Antigravity JSON config file.

    Args:
        cfg_path: Target JSON config path.
        label: Human-readable config label for error diagnostics.
        server: Persisted ConsoleMcpServerItem snapshot.
        connect: True to upsert entry, False to remove entry.
        create_if_missing: When False, skip writing if the file does not already exist.
    Return:
        None.
    """
    root, existed = _read_existing_json_root(cfg_path=cfg_path, label=label)
    if not existed and (not connect or not create_if_missing):
        return
    servers_existing = as_json_object(value=root.get("mcpServers"))
    servers_map: JsonObject = dict(servers_existing) if servers_existing is not None else {}
    if connect:
        prior = as_json_object(value=servers_map.get(server.server_id))
        servers_map[server.server_id] = _build_json_cli_entry(
            server=server,
            prior=prior,
            include_claude_type=False,
        )
        root["mcpServers"] = servers_map
    else:
        matching_keys = matching_mcp_table_keys(table=servers_map, server_id=server.server_id)
        if not matching_keys:
            return
        for key in matching_keys:
            servers_map.pop(key, None)
        root["mcpServers"] = servers_map
    serialized = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
    write_text_atomic_private(target_path=cfg_path, content=serialized)


def _sync_gemini_files(*, server: ConsoleMcpServerItem, connect: bool) -> None:
    """Sync Antigravity ``mcp_config.json`` and optional existing ``~/.gemini/settings.json``.

    Args:
        server: Persisted ConsoleMcpServerItem snapshot.
        connect: True to connect server, False to disconnect server.
    Return:
        None.
    """
    _sync_single_gemini_json(
        cfg_path=antigravity_config_path(),
        label="Antigravity mcp_config.json",
        server=server,
        connect=connect,
        create_if_missing=True,
    )
    gemini_settings = gemini_cli_settings_path()
    if gemini_settings.exists() or gemini_settings.is_symlink():
        _sync_single_gemini_json(
            cfg_path=gemini_settings,
            label="Gemini CLI settings.json",
            server=server,
            connect=connect,
            create_if_missing=False,
        )


def apply_cli_sync_mutations_sync(
    *,
    server: ConsoleMcpServerItem,
    bound_host_paths: tuple[str, ...],
    connect_clis: tuple[str, ...],
    disconnect_clis: tuple[str, ...],
) -> None:
    """Execute requested Codex, Claude, and Gemini config file mutations synchronously off-loop.

    Args:
        server: Persisted ConsoleMcpServerItem snapshot.
        bound_host_paths: Bound project host paths for workspace-scoped servers.
        connect_clis: Deduplicated ordered CLI target names to connect.
        disconnect_clis: Deduplicated ordered CLI target names to disconnect.
    Return:
        None.
    """
    for cli_target in connect_clis:
        if cli_target == McpCliEngineTargetEnum.CODEX.value:
            _sync_codex_file(server=server, connect=True)
        elif cli_target == McpCliEngineTargetEnum.CLAUDE.value:
            _sync_claude_file(server=server, bound_host_paths=bound_host_paths, connect=True)
        elif cli_target == McpCliEngineTargetEnum.GEMINI.value:
            _sync_gemini_files(server=server, connect=True)
    for cli_target in disconnect_clis:
        if cli_target == McpCliEngineTargetEnum.CODEX.value:
            _sync_codex_file(server=server, connect=False)
        elif cli_target == McpCliEngineTargetEnum.CLAUDE.value:
            _sync_claude_file(server=server, bound_host_paths=bound_host_paths, connect=False)
        elif cli_target == McpCliEngineTargetEnum.GEMINI.value:
            _sync_gemini_files(server=server, connect=False)
