"""Dynamic MCP server discovery and configuration synchronization for Codex and Antigravity."""

import asyncio
import hashlib
import json
import os
import tomllib
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from app.console.exceptions.console_exceptions import console_invalid_error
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
    ConsoleCacheKeyPrefixEnum,
    ConsoleHubBudgetEnum,
    ConsoleMcpClientEnum,
    McpTargetClientEnum,
    McpTransportKindEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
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


def _read_mcp_servers_map(*, cfg_path: Path) -> JsonObject | None:
    """Read and parse the ``mcpServers`` JSON object from one Antigravity config file.

    Args:
        cfg_path: Candidate ``mcp_config.json`` path.
    Return:
        Parsed ``mcpServers`` object, or None when absent or invalid JSON.
    """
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
    return as_json_object(value=root.get("mcpServers")) if root is not None else None


def _populate_antigravity_servers_from_map(
    *,
    items_by_id: dict[str, McpConnectionItem],
    servers: JsonObject,
    source_path: Path,
    plugin_dir: Path | None = None,
    manifest_name: str | None = None,
) -> None:
    """Populate items_by_id from one parsed Antigravity ``mcpServers`` map.

    Args:
        items_by_id: Mutable server map keyed by server ID.
        servers: Parsed ``mcpServers`` object.
        source_path: Config file path recorded on emitted items.
        plugin_dir: Optional installed plugin directory for manifest/endpoint fallback.
        manifest_name: Optional plugin manifest display name fallback.
    Return:
        None.
    """
    for key, entry in servers.items():
        entry_obj = as_json_object(value=entry)
        if entry_obj is None:
            continue
        disabled_val = entry_obj.get("disabled")
        enabled = not (isinstance(disabled_val, bool) and disabled_val)
        fallback_endpoint = f"plugin:{plugin_dir.name}" if plugin_dir is not None else key
        fallback_transport = (
            McpTransportKindEnum.PLUGIN.value
            if plugin_dir is not None
            else McpTransportKindEnum.STDIO.value
        )
        transport, endpoint = parse_mcp_transport_and_endpoint(
            entry=entry_obj,
            fallback_endpoint=fallback_endpoint,
            fallback_transport=fallback_transport,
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
            source_path=str(source_path),
            description=extract_mcp_description(
                server_id=key,
                entry=entry_obj,
                plugin_dir=plugin_dir,
                transport=transport,
                endpoint=endpoint,
            ),
        )


def _collect_antigravity_config_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with servers configured in ~/.gemini/antigravity/mcp_config.json.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    cfg_path = antigravity_config_path()
    servers = _read_mcp_servers_map(cfg_path=cfg_path)
    if servers is not None:
        _populate_antigravity_servers_from_map(
            items_by_id=items_by_id,
            servers=servers,
            source_path=cfg_path,
        )


def _collect_antigravity_plugin_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with MCP servers declared by installed Antigravity plugins.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    for entry in _sorted_child_dirs(root=antigravity_plugins_root(), skip_hidden=False):
        plugin_dir = Path(entry.path)
        mcp_file = plugin_dir / "mcp_config.json"
        servers = _read_mcp_servers_map(cfg_path=mcp_file)
        if servers is None:
            continue
        manifest_name, _ = read_plugin_manifest_meta(plugin_dir=plugin_dir)
        _populate_antigravity_servers_from_map(
            items_by_id=items_by_id,
            servers=servers,
            source_path=mcp_file,
            plugin_dir=plugin_dir,
            manifest_name=manifest_name,
        )


def _collect_antigravity_schema_servers(items_by_id: dict[str, McpConnectionItem]) -> None:
    """Populate items_by_id with MCP servers discovered solely via Antigravity schema directories.

    Args:
        items_by_id: Mutable server map keyed by server ID.
    Return:
        None.
    """
    covered_lower = {k.lower() for k in items_by_id}
    for entry in _sorted_child_dirs(root=antigravity_mcp_schemas_root(), skip_hidden=True):
        schema_dir = Path(entry.path)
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


def _write_text_atomic_private(*, target_path: Path, content: str) -> None:
    """Atomically write UTF-8 text to a non-symlink config file with 0o600 permissions.

    Args:
        target_path: Destination configuration file path.
        content: Complete UTF-8 text payload to persist.
    Return:
        None.
    """
    if target_path.is_symlink():
        raise console_invalid_error(message="MCP configuration target must not be a symbolic link")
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


def _upsert_antigravity_mcp(*, req: UpsertMcpConnectionRequest) -> None:
    """Write or update an MCP entry in ~/.gemini/antigravity/mcp_config.json.

    Args:
        req: Validated connection request.
    Return:
        None.
    """
    cfg_path = antigravity_config_path()
    current: dict[str, JsonObject] = {}
    servers = _read_mcp_servers_map(cfg_path=cfg_path)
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
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _write_text_atomic_private(target_path=cfg_path, content=serialized)


def _upsert_codex_mcp(*, req: UpsertMcpConnectionRequest) -> None:
    """Append an [mcp_servers.<id>] section in ~/.codex/config.toml if missing.

    Args:
        req: Validated connection request.
    Return:
        None.
    """
    cfg_path = codex_config_path()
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
        encoded_url = json.dumps(req.endpoint, ensure_ascii=False)
        block = f"\n[mcp_servers.{safe_id}]\nurl = {encoded_url}\n"
    else:
        parts = [part for part in req.endpoint.split(" ") if part]
        cmd = parts[0] if parts else req.endpoint
        encoded_cmd = json.dumps(cmd, ensure_ascii=False)
        args_json = json.dumps(parts[1:], ensure_ascii=False) if len(parts) > 1 else "[]"
        block = f"\n[mcp_servers.{safe_id}]\ncommand = {encoded_cmd}\nargs = {args_json}\n"
    _write_text_atomic_private(
        target_path=cfg_path,
        content=existing_text.rstrip() + "\n" + block,
    )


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


def _sorted_child_dirs(*, root: Path, skip_hidden: bool) -> list[os.DirEntry[str]]:
    """Return immediate non-symlink subdirectories of ``root`` sorted case-insensitively.

    Args:
        root: Candidate parent directory.
        skip_hidden: When True, ignore directories whose names start with ``.``.
    Return:
        Sorted list of os.DirEntry objects, or an empty list if absent/unreadable.
    """
    if not root.is_dir():
        return []
    try:
        with os.scandir(root) as it:
            return sorted(
                (
                    entry
                    for entry in it
                    if (not skip_hidden or not entry.name.startswith("."))
                    and not entry.is_symlink()
                    and entry.is_dir(follow_symlinks=False)
                ),
                key=lambda item: item.name.lower(),
            )
    except OSError:
        return []


def _lstat_token(*, path: Path) -> str:
    """Read a lightweight non-following stat fingerprint token for one file or directory.

    Args:
        path: Candidate config file or directory path.
    Return:
        Deterministic stat token, or ``"0:0"`` when the path is absent or inaccessible.
    """
    try:
        st = path.lstat()
    except OSError:
        return "0:0"
    return f"{st.st_mtime_ns}:{st.st_ctime_ns}:{st.st_size}:{st.st_ino}:{st.st_mode}"


def _append_plugin_dir_tokens(
    *,
    plugins_root: Path,
    parts: list[str],
    max_entries: int,
) -> bool:
    """Append stat tokens for installed Antigravity plugin manifests and MCP configs.

    Args:
        plugins_root: Root directory ``~/.gemini/config/plugins``.
        parts: Accumulator of deterministic fingerprint entries.
        max_entries: Maximum fingerprint entry cap before aborting caching.
    Return:
        True when fingerprinting stayed within ``max_entries``, else False.
    """
    for entry in _sorted_child_dirs(root=plugins_root, skip_hidden=False):
        if len(parts) + 3 > max_entries:
            return False
        plugin_dir = Path(entry.path)
        parts.extend(
            (
                f"pd:{entry.name}:{_lstat_token(path=plugin_dir)}",
                f"pm:{entry.name}:{_lstat_token(path=plugin_dir / 'mcp_config.json')}",
                f"pj:{entry.name}:{_lstat_token(path=plugin_dir / 'plugin.json')}",
            )
        )
    return True


def _append_schema_dir_tokens(
    *,
    schemas_root: Path,
    parts: list[str],
    max_entries: int,
) -> bool:
    """Append stat tokens for Antigravity MCP schema directories and inspected JSON files.

    Args:
        schemas_root: Root directory ``~/.gemini/antigravity/mcp``.
        parts: Accumulator of deterministic fingerprint entries.
        max_entries: Maximum fingerprint entry cap before aborting caching.
    Return:
        True when fingerprinting stayed within ``max_entries``, else False.
    """
    inspect_limit = int(ConsoleHubBudgetEnum.SCHEMA_INSPECT_MAX_FILES)
    for entry in _sorted_child_dirs(root=schemas_root, skip_hidden=True):
        if len(parts) + 3 > max_entries:
            return False
        schema_dir = Path(entry.path)
        parts.append(f"sd:{entry.name}:{_lstat_token(path=schema_dir)}")
        parts.append(f"si:{entry.name}:{_lstat_token(path=schema_dir / 'instructions.md')}")
        try:
            with os.scandir(schema_dir) as child_it:
                json_files = sorted(
                    (
                        c
                        for c in child_it
                        if not c.is_symlink()
                        and c.is_file(follow_symlinks=False)
                        and c.name.endswith(".json")
                        and len(c.name) > 5
                    ),
                    key=lambda item: item.name,
                )
        except OSError:
            continue
        parts.append(f"sc:{entry.name}:{len(json_files)}")
        for jf in json_files[:inspect_limit]:
            if len(parts) >= max_entries:
                return False
            parts.append(f"sj:{entry.name}/{jf.name}:{_lstat_token(path=Path(jf.path))}")
    return True


def compute_mcp_discovery_cache_key() -> str | None:
    """Compute a stat/mtime-fingerprinted Redis cache key for MCP discovery snapshots.

    Args:
        None.
    Return:
        Logical Redis key ``mcp:discovery:<sha256>``, or None when entry budget overflows.
    """
    max_entries = int(ConsoleHubBudgetEnum.MCP_FINGERPRINT_MAX_ENTRIES)
    codex_cfg, agy_cfg = codex_config_path(), antigravity_config_path()
    plugins_root, schemas_root = antigravity_plugins_root(), antigravity_mcp_schemas_root()
    parts: list[str] = [
        f"codex:{codex_cfg}:{_lstat_token(path=codex_cfg)}",
        f"agy:{agy_cfg}:{_lstat_token(path=agy_cfg)}",
        f"plugins:{plugins_root}:{_lstat_token(path=plugins_root)}",
        f"schemas:{schemas_root}:{_lstat_token(path=schemas_root)}",
    ]
    plugins_ok = _append_plugin_dir_tokens(
        plugins_root=plugins_root, parts=parts, max_entries=max_entries
    )
    schemas_ok = plugins_ok and _append_schema_dir_tokens(
        schemas_root=schemas_root, parts=parts, max_entries=max_entries
    )
    if not schemas_ok:
        return None
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return f"{ConsoleCacheKeyPrefixEnum.MCP_DISCOVERY}{digest}"


async def _list_mcp_connections_cached(
    *,
    cache_store: RedisCacheStore | None,
) -> McpConnectionsResponse:
    """Load MCP discovery inventory via mtime-keyed Redis single-flight caching.

    Args:
        cache_store: Optional shared RedisCacheStore.
    Return:
        Cached or freshly scanned McpConnectionsResponse.
    """
    if cache_store is None or not cache_store.pool.config.enabled:
        return await asyncio.to_thread(build_mcp_connections_response)
    cache_key = await asyncio.to_thread(compute_mcp_discovery_cache_key)
    if cache_key is None:
        return await asyncio.to_thread(build_mcp_connections_response)

    async def _compute_json() -> str:
        fresh = await asyncio.to_thread(build_mcp_connections_response)
        return fresh.model_dump_json()

    cached_json = await cache_store.fetch_or_compute_singleflight(
        key=cache_key,
        ttl_seconds=int(ConsoleHubBudgetEnum.MCP_DISCOVERY_CACHE_TTL_SECONDS),
        compute=_compute_json,
    )
    try:
        return McpConnectionsResponse.model_validate_json(cached_json)
    except ValidationError:
        await cache_store.delete_keys(keys=(cache_key,))
        return await asyncio.to_thread(build_mcp_connections_response)


async def _upsert_mcp_connection_and_invalidate(
    *,
    payload: UpsertMcpConnectionRequest,
    cache_store: RedisCacheStore | None,
) -> McpConnectionsResponse:
    """Persist an MCP connection update and evict stale discovery cache keys.

    Args:
        payload: Validated MCP connection upsert request.
        cache_store: Optional shared RedisCacheStore to evict.
    Return:
        Updated McpConnectionsResponse.
    """
    cache_active = cache_store is not None and cache_store.pool.config.enabled
    previous_key = (
        await asyncio.to_thread(compute_mcp_discovery_cache_key) if cache_active else None
    )
    result = await asyncio.to_thread(upsert_mcp_connection, payload=payload)
    if cache_store is not None and cache_active:
        new_key = await asyncio.to_thread(compute_mcp_discovery_cache_key)
        evict_keys = tuple(dict.fromkeys(k for k in (previous_key, new_key) if k is not None))
        if evict_keys:
            await cache_store.delete_keys(keys=evict_keys)
    return result


class ConsoleMcpDiscoveryApplication:
    """Coordinate dynamic MCP server discovery and configuration synchronization."""

    def __init__(self, *, cache_store: RedisCacheStore | None = None) -> None:
        """Bind an optional shared RedisCacheStore for discovery caching.

        Args:
            cache_store: Optional application-scoped RedisCacheStore.
        Return:
            None.
        """
        self._cache_store = cache_store

    async def list_connections(self) -> McpConnectionsResponse:
        """Build or read a cached McpConnectionsResponse snapshot across Codex and Antigravity.

        Args:
            None.
        Return:
            McpConnectionsResponse.
        """
        result = await _list_mcp_connections_cached(cache_store=self._cache_store)
        return result

    async def upsert_connection(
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
        result = await _upsert_mcp_connection_and_invalidate(
            payload=payload,
            cache_store=self._cache_store,
        )
        return result
