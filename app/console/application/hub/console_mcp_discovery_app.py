"""Dynamic MCP server discovery and configuration synchronization for Codex and Antigravity."""

import json
import tomllib
from pathlib import Path

from app.console.schema.hub.console_hub_schema import (
    McpConnectionItem,
    McpConnectionsResponse,
    UpsertMcpConnectionRequest,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    first_non_empty_str,
)
from app.console.utils.mcp_parser_utils import (
    antigravity_config_path,
    antigravity_mcp_schemas_root,
    antigravity_plugins_root,
    build_mcp_catalog,
    canonical_schema_server_id,
    codex_config_path,
    extract_mcp_description,
    parse_mcp_transport_and_endpoint,
    read_plugin_manifest_meta,
    read_schema_dir_description,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    HTTP_MCP_TRANSPORTS,
    ConsoleMcpClientEnum,
    McpTargetClientEnum,
    McpTransportKindEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import read_bounded_utf8_text

_MCP_CONFIG_MAX_BYTES = 1_048_576


def _read_codex_mcp_servers() -> list[McpConnectionItem]:
    """Parse MCP servers from ~/.codex/config.toml safely.

    Args:
        None.
    Return:
        List of McpConnectionItem entries for Codex.
    """
    cfg_path = codex_config_path()
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        return []
    try:
        parsed = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError:
        return []
    mcp_section = as_json_object(value=parsed.get("mcp_servers"))
    if mcp_section is None:
        return []
    items: list[McpConnectionItem] = []
    for key, entry in mcp_section.items():
        entry_obj = as_json_object(value=entry)
        if entry_obj is None:
            continue
        enabled_val = entry_obj.get("enabled")
        enabled = enabled_val if isinstance(enabled_val, bool) else True
        transport, endpoint = parse_mcp_transport_and_endpoint(
            entry=entry_obj,
            fallback_endpoint=key,
        )
        display_name = (
            first_non_empty_str(values=(entry_obj.get("name"), entry_obj.get("displayName"))) or key
        )
        items.append(
            McpConnectionItem(
                id=key,
                name=display_name,
                client=ConsoleMcpClientEnum.CODEX.value,
                transport=transport,
                endpoint=endpoint,
                enabled=enabled,
                source_path=str(cfg_path),
                description=extract_mcp_description(
                    server_id=key,
                    entry=entry_obj,
                    transport=transport,
                    endpoint=endpoint,
                ),
            )
        )
    return items


def _collect_antigravity_config_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with servers configured in ~/.gemini/antigravity/mcp_config.json.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    cfg_path = antigravity_config_path()
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is None:
        return
    try:
        decoded = decode_json(payload=raw_text.encode("utf-8"))
    except ValueError:
        return
    root = as_json_object(value=decoded)
    servers = as_json_object(value=root.get("mcpServers")) if root is not None else None
    if servers is None:
        return
    for key, entry in servers.items():
        entry_obj = as_json_object(value=entry)
        if entry_obj is None:
            continue
        disabled_val = entry_obj.get("disabled")
        enabled = not (isinstance(disabled_val, bool) and disabled_val)
        transport, endpoint = parse_mcp_transport_and_endpoint(
            entry=entry_obj,
            fallback_endpoint=key,
        )
        display_name = (
            first_non_empty_str(values=(entry_obj.get("name"), entry_obj.get("displayName"))) or key
        )
        items_by_id[key] = McpConnectionItem(
            id=key,
            name=display_name,
            client=ConsoleMcpClientEnum.ANTIGRAVITY.value,
            transport=transport,
            endpoint=endpoint,
            enabled=enabled,
            source_path=str(cfg_path),
            description=extract_mcp_description(
                server_id=key,
                entry=entry_obj,
                transport=transport,
                endpoint=endpoint,
            ),
        )


def _collect_antigravity_plugin_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with MCP servers declared by installed Antigravity plugins.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    plugins_root = antigravity_plugins_root()
    if not plugins_root.is_dir():
        return
    try:
        plugin_dirs: list[Path] = sorted(plugins_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return
    for plugin_dir in plugin_dirs:
        if not plugin_dir.is_dir() or plugin_dir.is_symlink():
            continue
        mcp_file = plugin_dir / "mcp_config.json"
        raw_text = read_bounded_utf8_text(
            path=mcp_file,
            max_bytes=_MCP_CONFIG_MAX_BYTES,
            allow_symlinks=False,
        )
        if raw_text is None:
            continue
        try:
            decoded = decode_json(payload=raw_text.encode("utf-8"))
        except ValueError:
            continue
        root = as_json_object(value=decoded)
        servers = as_json_object(value=root.get("mcpServers")) if root is not None else None
        if servers is None:
            continue
        manifest_name, _ = read_plugin_manifest_meta(plugin_dir=plugin_dir)
        for key, entry in servers.items():
            entry_obj = as_json_object(value=entry)
            if entry_obj is None:
                continue
            disabled_val = entry_obj.get("disabled")
            enabled = not (isinstance(disabled_val, bool) and disabled_val)
            transport, endpoint = parse_mcp_transport_and_endpoint(
                entry=entry_obj,
                fallback_endpoint=f"plugin:{plugin_dir.name}",
                fallback_transport=McpTransportKindEnum.PLUGIN.value,
            )
            display_name = (
                first_non_empty_str(values=(entry_obj.get("name"), entry_obj.get("displayName")))
                or manifest_name
                or key
            )
            items_by_id[key] = McpConnectionItem(
                id=key,
                name=display_name,
                client=ConsoleMcpClientEnum.ANTIGRAVITY.value,
                transport=transport,
                endpoint=endpoint,
                enabled=enabled,
                source_path=str(mcp_file),
                description=extract_mcp_description(
                    server_id=key,
                    entry=entry_obj,
                    plugin_dir=plugin_dir,
                    transport=transport,
                    endpoint=endpoint,
                ),
            )


def _collect_antigravity_schema_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with MCP servers discovered solely via Antigravity schema directories.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    schemas_root = antigravity_mcp_schemas_root()
    if not schemas_root.is_dir():
        return
    covered_lower = {k.lower() for k in items_by_id}
    try:
        schema_dirs: list[Path] = sorted(schemas_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return
    for schema_dir in schema_dirs:
        if not schema_dir.is_dir() or schema_dir.is_symlink() or schema_dir.name.startswith("."):
            continue
        canonical_id = canonical_schema_server_id(dir_name=schema_dir.name)
        if canonical_id.lower() in covered_lower or schema_dir.name.lower() in covered_lower:
            continue
        schema_desc = read_schema_dir_description(schema_dir=schema_dir)
        if schema_desc is None:
            continue
        items_by_id[canonical_id] = McpConnectionItem(
            id=canonical_id,
            name=canonical_id,
            client=ConsoleMcpClientEnum.ANTIGRAVITY.value,
            transport=McpTransportKindEnum.STDIO.value,
            endpoint=str(schema_dir),
            enabled=True,
            source_path=str(schema_dir),
            description=schema_desc,
        )
        covered_lower.add(canonical_id.lower())


def _read_antigravity_mcp_servers() -> list[McpConnectionItem]:
    """Read MCP servers dynamically from Antigravity config, installed plugins, and tool schemas.

    Args:
        None.
    Return:
        List of McpConnectionItem entries for Antigravity.
    """
    items_by_id: dict[str, McpConnectionItem] = {}
    _collect_antigravity_config_servers(items_by_id=items_by_id)
    _collect_antigravity_plugin_servers(items_by_id=items_by_id)
    _collect_antigravity_schema_servers(items_by_id=items_by_id)
    result = list(items_by_id.values())
    return result


def build_mcp_connections_response() -> McpConnectionsResponse:
    """Build the full McpConnectionsResponse snapshot.

    Args:
        None.
    Return:
        McpConnectionsResponse.
    """
    codex_servers = _read_codex_mcp_servers()
    agy_servers = _read_antigravity_mcp_servers()
    catalog = build_mcp_catalog(codex_items=codex_servers, agy_items=agy_servers)
    result = McpConnectionsResponse(
        codex_config_path=str(codex_config_path()),
        antigravity_config_path=str(antigravity_config_path()),
        codex_servers=codex_servers,
        antigravity_servers=agy_servers,
        catalog=catalog,
    )
    return result


def _upsert_antigravity_mcp(*, req: UpsertMcpConnectionRequest) -> None:
    """Write or update an MCP entry in ~/.gemini/antigravity/mcp_config.json.

    Args:
        req: Validated connection request.
    Return:
        None.
    """
    cfg_path = antigravity_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    current: dict[str, JsonObject] = {}
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is not None:
        try:
            loaded = decode_json(payload=raw_text.encode("utf-8"))
        except ValueError:
            loaded = None
        root = as_json_object(value=loaded)
        servers = as_json_object(value=root.get("mcpServers")) if root is not None else None
        if servers is not None:
            for key, value in servers.items():
                entry_obj = as_json_object(value=value)
                if entry_obj is not None:
                    current[key] = entry_obj

    if req.transport in HTTP_MCP_TRANSPORTS or req.endpoint.startswith("http"):
        current[req.id] = {"url": req.endpoint, "description": req.description}
    else:
        parts = [part for part in req.endpoint.split(" ") if part]
        cmd = parts[0] if parts else req.endpoint
        args: list[JsonValue] = list(parts[1:]) if len(parts) > 1 else []
        current[req.id] = {"command": cmd, "args": args, "description": req.description}

    payload = {"mcpServers": current}
    cfg_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _upsert_codex_mcp(*, req: UpsertMcpConnectionRequest) -> None:
    """Append an [mcp_servers.<id>] section in ~/.codex/config.toml if missing.

    Args:
        req: Validated connection request.
    Return:
        None.
    """
    cfg_path = codex_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    existing_text = ""
    raw_text = read_bounded_utf8_text(
        path=cfg_path,
        max_bytes=_MCP_CONFIG_MAX_BYTES,
        allow_symlinks=False,
    )
    if raw_text is not None:
        existing_text = raw_text
        try:
            parsed = tomllib.loads(existing_text)
            mcp_sec = as_json_object(value=parsed.get("mcp_servers"))
            if mcp_sec is not None and req.id in mcp_sec:
                return
        except tomllib.TOMLDecodeError:
            pass

    safe_id = "".join(ch for ch in req.id if ch.isalnum() or ch in ("_", "-"))
    if not safe_id:
        return
    if req.transport in HTTP_MCP_TRANSPORTS or req.endpoint.startswith("http"):
        block = f'\n[mcp_servers.{safe_id}]\nurl = "{req.endpoint}"\n'
    else:
        parts = [part for part in req.endpoint.split(" ") if part]
        cmd = parts[0] if parts else req.endpoint
        args_json = json.dumps(parts[1:]) if len(parts) > 1 else "[]"
        block = f'\n[mcp_servers.{safe_id}]\ncommand = "{cmd}"\nargs = {args_json}\n'
    cfg_path.write_text(existing_text.rstrip() + "\n" + block, encoding="utf-8")


def upsert_mcp_connection(payload: UpsertMcpConnectionRequest) -> McpConnectionsResponse:
    """Upsert an MCP connection into Codex, Antigravity, or both and return updated inventory.

    Args:
        payload: Validated upsert request.
    Return:
        McpConnectionsResponse.
    """
    if payload.target in (McpTargetClientEnum.BOTH.value, McpTargetClientEnum.CODEX.value):
        _upsert_codex_mcp(req=payload)
    if payload.target in (McpTargetClientEnum.BOTH.value, McpTargetClientEnum.ANTIGRAVITY.value):
        _upsert_antigravity_mcp(req=payload)
    result = build_mcp_connections_response()
    return result


class ConsoleMcpDiscoveryApplication:
    """Coordinate dynamic MCP server discovery and configuration synchronization."""

    def list_connections(self) -> McpConnectionsResponse:
        """Build the full McpConnectionsResponse snapshot across Codex and Antigravity.

        Args:
            None.
        Return:
            McpConnectionsResponse.
        """
        result = build_mcp_connections_response()
        return result

    def upsert_connection(
        self,
        *,
        payload: UpsertMcpConnectionRequest,
    ) -> McpConnectionsResponse:
        """Upsert an MCP connection into Codex, Antigravity, or both.

        Args:
            payload: Validated MCP connection upsert request.
        Return:
            Updated McpConnectionsResponse.
        """
        result = upsert_mcp_connection(payload=payload)
        return result
