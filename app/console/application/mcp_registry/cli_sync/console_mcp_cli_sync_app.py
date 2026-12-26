"""3-CLI (Codex, Claude, Gemini) MCP connection status overview and sync orchestration."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_mcp_discovery_app import compute_mcp_discovery_cache_key
from app.console.application.mcp_registry.cli_sync.console_mcp_cli_file_writers import (
    apply_cli_sync_mutations_sync,
    matching_mcp_table_keys,
    normalize_host_path_variants,
)
from app.console.application.mcp_registry.console_mcp_discovery_parsers import (
    read_claude_project_mcp_tables,
    read_json_mcp_table,
    read_toml_mcp_table,
)
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    resolve_canonical_mcp_workspace_id,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    require_valid_mcp_server_id,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    load_ordered_mcp_servers,
    orm_to_mcp_server_item,
)
from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.schema.mcp_registry.console_mcp_cli_sync_schema import (
    McpCliConfigPathsSchema,
    McpCliSyncOverviewResponse,
    McpServerCliSyncStatusItem,
    SyncMcpServerCliTargetsRequest,
)
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.console.utils.json_field_utils import as_json_object
from app.console.utils.mcp_parser_utils import (
    antigravity_config_path,
    antigravity_plugins_root,
    claude_code_config_path,
    claude_desktop_config_path,
    codex_config_path,
    gemini_cli_settings_path,
)
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import McpScopeEnum
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonObject
from app.shared.utils.file_safety import is_non_symlink_directory


@dataclass(frozen=True, slots=True, kw_only=True)
class _ProjectHostBinding:
    """Immutable projection of one ConsoleProjectORM row for CLI host-path resolution."""

    project_id: str
    canonical_workspace_id: str
    host_path: str


def _table_contains_active_server(
    *,
    table: JsonObject | None,
    server_id: str,
    check_enabled_flag: bool,
    check_disabled_flag: bool,
) -> bool:
    """Report whether ``server_id`` is present and active inside one parsed MCP server table.

    Args:
        table: Parsed MCP server table or None when absent.
        server_id: Canonical MCP server identifier slug.
        check_enabled_flag: When True, ignore entries with ``enabled is False`` (Codex).
        check_disabled_flag: When True, ignore entries with ``disabled is True`` (Gemini/Claude).
    Return:
        True when at least one matching entry is active.
    """
    if table is None:
        return False
    for raw_key in matching_mcp_table_keys(table=table, server_id=server_id):
        entry = as_json_object(value=table.get(raw_key))
        if entry is None:
            continue
        if check_enabled_flag and entry.get("enabled") is False:
            continue
        if check_disabled_flag and entry.get("disabled") is True:
            continue
        return True
    return False


def _read_plugin_mcp_tables() -> list[JsonObject]:
    """Read all ``mcpServers`` tables from installed Antigravity plugins.

    Args:
        None.
    Return:
        List of parsed plugin ``mcpServers`` dictionaries.
    """
    plugins_root = antigravity_plugins_root()
    if not is_non_symlink_directory(path=plugins_root):
        return []
    tables: list[JsonObject] = []
    try:
        children = sorted(plugins_root.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        return []
    for child in children:
        if not is_non_symlink_directory(path=child):
            continue
        table = read_json_mcp_table(cfg_path=child / "mcp_config.json")
        if table is not None:
            tables.append(table)
    return tables


def _build_server_host_paths(
    *,
    server: ConsoleMcpServerItem,
    selected_host_paths: tuple[str, ...],
    host_paths_by_ws: dict[str, list[str]],
) -> tuple[str, ...]:
    """Collect deduplicated project host paths relevant to one server's CLI status check.

    Args:
        server: Registered ConsoleMcpServerItem being inspected.
        selected_host_paths: Project host paths filtered to the active workspace (or all).
        host_paths_by_ws: Lookup mapping lowercase workspace/project IDs to host paths.
    Return:
        Ordered deduplicated tuple of host path strings.
    """
    paths: list[str] = list(selected_host_paths)
    if server.scope == McpScopeEnum.WORKSPACE.value:
        for ws_id in server.workspace_ids:
            paths.extend(host_paths_by_ws.get(ws_id.strip().lower(), []))
    result = tuple(dict.fromkeys(paths))
    return result


def _scan_cli_sync_overview_sync(
    *,
    servers: list[ConsoleMcpServerItem],
    bindings: list[_ProjectHostBinding],
    canonical_workspace_id: str | None,
) -> McpCliSyncOverviewResponse:
    """Synchronously read Codex, Claude, and Gemini configs to build the CLI status overview.

    Args:
        servers: Ordered registered ConsoleMcpServerItem snapshots.
        bindings: Registered Console project host-path bindings.
        canonical_workspace_id: Canonical lowercase target workspace UUID or None.
    Return:
        Validated McpCliSyncOverviewResponse snapshot.
    """
    codex_cfg = codex_config_path()
    claude_cfg = claude_code_config_path()
    claude_desktop_cfg = claude_desktop_config_path()
    agy_cfg = antigravity_config_path()
    gemini_settings_cfg = gemini_cli_settings_path()

    codex_global = read_toml_mcp_table(cfg_path=codex_cfg)
    claude_global = read_json_mcp_table(cfg_path=claude_cfg)
    claude_desktop = read_json_mcp_table(cfg_path=claude_desktop_cfg)
    claude_proj_tables = read_claude_project_mcp_tables(cfg_path=claude_cfg)
    agy_global = read_json_mcp_table(cfg_path=agy_cfg)
    gemini_global = read_json_mcp_table(cfg_path=gemini_settings_cfg)
    plugin_tables = _read_plugin_mcp_tables()

    host_paths_by_ws: dict[str, list[str]] = {}
    selected_paths_list: list[str] = []
    for binding in bindings:
        for ws_key in (binding.canonical_workspace_id, binding.project_id):
            host_paths_by_ws.setdefault(ws_key, []).append(binding.host_path)
        if canonical_workspace_id is None or canonical_workspace_id in (
            binding.canonical_workspace_id,
            binding.project_id,
        ):
            selected_paths_list.append(binding.host_path)
    selected_host_paths = tuple(dict.fromkeys(selected_paths_list))

    ws_codex_cache: dict[str, JsonObject | None] = {}
    ws_mcp_json_cache: dict[str, JsonObject | None] = {}
    ws_gemini_cache: dict[str, JsonObject | None] = {}
    all_relevant_paths = set(selected_host_paths)
    for server in servers:
        all_relevant_paths.update(
            _build_server_host_paths(
                server=server,
                selected_host_paths=selected_host_paths,
                host_paths_by_ws=host_paths_by_ws,
            )
        )
    for host_path in all_relevant_paths:
        project_dir = Path(host_path)
        if not is_non_symlink_directory(path=project_dir):
            ws_codex_cache[host_path] = None
            ws_mcp_json_cache[host_path] = None
            ws_gemini_cache[host_path] = None
            continue
        ws_codex_cache[host_path] = read_toml_mcp_table(
            cfg_path=project_dir / ".codex" / "config.toml"
        )
        ws_mcp_json_cache[host_path] = read_json_mcp_table(cfg_path=project_dir / ".mcp.json")
        ws_gemini_cache[host_path] = read_json_mcp_table(
            cfg_path=project_dir / ".gemini" / "settings.json"
        )

    status_items: list[McpServerCliSyncStatusItem] = []
    for server in servers:
        sid = server.server_id
        server_paths = _build_server_host_paths(
            server=server,
            selected_host_paths=selected_host_paths,
            host_paths_by_ws=host_paths_by_ws,
        )
        codex_connected = _table_contains_active_server(
            table=codex_global,
            server_id=sid,
            check_enabled_flag=True,
            check_disabled_flag=False,
        ) or any(
            _table_contains_active_server(
                table=ws_codex_cache.get(hp),
                server_id=sid,
                check_enabled_flag=True,
                check_disabled_flag=False,
            )
            for hp in server_paths
        )

        claude_tables: list[JsonObject | None] = [claude_global, claude_desktop]
        for hp in server_paths:
            claude_tables.append(ws_mcp_json_cache.get(hp))
            for variant in normalize_host_path_variants(host_path=hp):
                if variant in claude_proj_tables:
                    claude_tables.append(claude_proj_tables[variant])
                    break
        claude_connected = any(
            _table_contains_active_server(
                table=tbl,
                server_id=sid,
                check_enabled_flag=False,
                check_disabled_flag=True,
            )
            for tbl in claude_tables
        )

        gemini_tables: list[JsonObject | None] = [agy_global, gemini_global, *plugin_tables]
        gemini_tables.extend(ws_gemini_cache.get(hp) for hp in server_paths)
        gemini_connected = any(
            _table_contains_active_server(
                table=tbl,
                server_id=sid,
                check_enabled_flag=False,
                check_disabled_flag=True,
            )
            for tbl in gemini_tables
        )

        status_items.append(
            McpServerCliSyncStatusItem(
                serverId=sid,
                codex=codex_connected,
                claude=claude_connected,
                gemini=gemini_connected,
            )
        )

    result = McpCliSyncOverviewResponse(
        cliConfigPaths=McpCliConfigPathsSchema(
            codex=str(codex_cfg),
            claude=str(claude_cfg),
            gemini=str(agy_cfg),
        ),
        servers=status_items,
    )
    return result


async def _load_project_host_bindings(*, session: AsyncSession) -> list[_ProjectHostBinding]:
    """Load all registered Console projects as immutable host-path bindings.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of _ProjectHostBinding entries.
    """
    stmt = select(ConsoleProjectORM).order_by(
        ConsoleProjectORM.updated_at_ms.desc(),
        ConsoleProjectORM.project_id.asc(),
    )
    rows = list((await session.scalars(stmt)).all())
    bindings = [
        _ProjectHostBinding(
            project_id=row.project_id.strip().lower(),
            canonical_workspace_id=(row.adopted_workspace_id or row.project_id).strip().lower(),
            host_path=row.host_path,
        )
        for row in rows
    ]
    return bindings


async def read_mcp_cli_sync_overview(
    *,
    session: AsyncSession,
    workspace_id: UUID | None,
) -> McpCliSyncOverviewResponse:
    """Compute live 3-CLI connection booleans across Codex, Claude, and Gemini host configs.

    Args:
        session: Open async console database session.
        workspace_id: Optional target workspace UUID scoping project-local checks.
    Return:
        McpCliSyncOverviewResponse carrying host config paths and per-server statuses.
    """
    servers = await load_ordered_mcp_servers(session=session)
    bindings = await _load_project_host_bindings(session=session)
    raw_ws = str(workspace_id) if workspace_id is not None else None
    canonical_ws = await resolve_canonical_mcp_workspace_id(session=session, workspace_id=raw_ws)
    result = await asyncio.to_thread(
        _scan_cli_sync_overview_sync,
        servers=servers,
        bindings=bindings,
        canonical_workspace_id=canonical_ws,
    )
    return result


async def sync_mcp_server_to_clis(
    *,
    session: AsyncSession,
    cache_store: RedisCacheStore,
    server_id: str,
    request: SyncMcpServerCliTargetsRequest,
) -> McpCliSyncOverviewResponse:
    """Connect and/or disconnect one registered MCP server across host CLIs atomically.

    Args:
        session: Open async console database session.
        cache_store: Shared RedisCacheStore whose MCP discovery cache is evicted on write.
        server_id: URL path MCP server identifier slug.
        request: Validated CLI targets to connect and/or disconnect plus optional workspaceId.
    Return:
        Fresh McpCliSyncOverviewResponse reflecting post-mutation host config state.
    """
    normalized_server_id = require_valid_mcp_server_id(server_id=server_id)
    row = await session.get(ConsoleMcpServerORM, normalized_server_id)
    if row is None:
        raise BaseExcept(
            status_code=status.HTTP_404_NOT_FOUND,
            code="MCP_SERVER_NOT_FOUND",
            message=f"MCP server '{normalized_server_id}' is not registered in Console catalog",
            retryable=False,
        )
    server = orm_to_mcp_server_item(row=row)
    bindings = await _load_project_host_bindings(session=session)
    bound_ws_set = {ws.strip().lower() for ws in server.workspace_ids}
    bound_host_paths = tuple(
        dict.fromkeys(
            binding.host_path
            for binding in bindings
            if binding.canonical_workspace_id in bound_ws_set or binding.project_id in bound_ws_set
        )
    )
    cache_active = cache_store.pool.config.enabled
    previous_key = (
        await asyncio.to_thread(compute_mcp_discovery_cache_key) if cache_active else None
    )
    await asyncio.to_thread(
        apply_cli_sync_mutations_sync,
        server=server,
        bound_host_paths=bound_host_paths,
        connect_clis=tuple(str(item) for item in request.connect_clis),
        disconnect_clis=tuple(str(item) for item in request.disconnect_clis),
    )
    if cache_active:
        new_key = await asyncio.to_thread(compute_mcp_discovery_cache_key)
        evict_keys = tuple(dict.fromkeys(k for k in (previous_key, new_key) if k is not None))
        if evict_keys:
            await cache_store.delete_keys(keys=evict_keys)
    result = await read_mcp_cli_sync_overview(session=session, workspace_id=request.workspace_id)
    return result
