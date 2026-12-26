"""1-click discovery scanner orchestrating built-in, global CLI, and workspace MCP configs."""

import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_discovery_parsers import (
    ProjectScanRoot,
    WorkspaceAffinityTarget,
    build_affinity_targets,
    build_candidate_from_entry,
    load_project_scan_roots,
    read_claude_project_mcp_tables,
    read_json_mcp_table,
    read_toml_mcp_table,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    is_runner_sync_eligible_stdio_command,
    resolve_stdio_command_path,
)
from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.schema.mcp_registry.console_mcp_discovery_schema import (
    DiscoveredMcpCandidateItem,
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
    read_plugin_manifest_meta,
)
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpDiscoverySourceEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.utils.file_safety import is_non_symlink_directory

_HETERARCHY_BUILTIN_URI = "builtin://heterarchy-gateway/mcp"
_HETERARCHY_LOCAL_MCP_URL = "http://127.0.0.1:7979/mcp"
_LOCAL_ALEXANDRIA_WRAPPER_BIN = "heterarchy-alexandria-mcp"
_LOOPBACK_HOSTS: tuple[str, ...] = ("127.0.0.1", "::1", "localhost")


def _rebuild_candidate(
    *,
    base: DiscoveredMcpCandidateItem,
    suggested_workspace_ids: list[str] | None = None,
    description: str | None = None,
) -> DiscoveredMcpCandidateItem:
    """Create a strictly validated DiscoveredMcpCandidateItem copy with updated metadata.

    Args:
        base: Existing validated DiscoveredMcpCandidateItem.
        suggested_workspace_ids: Optional replacement workspace UUID list.
        description: Optional replacement description text.
    Return:
        Fresh strictly validated DiscoveredMcpCandidateItem.
    """
    result = DiscoveredMcpCandidateItem(
        serverId=base.server_id,
        displayName=base.display_name,
        source=base.source,
        sourcePath=base.source_path,
        transport=base.transport,
        command=base.command,
        args=list(base.args),
        url=base.url,
        envKeys=list(base.env_keys),
        suggestedAccessClass=base.suggested_access_class,
        suggestedScope=base.suggested_scope,
        suggestedWorkspaceIds=(
            list(suggested_workspace_ids)
            if suggested_workspace_ids is not None
            else list(base.suggested_workspace_ids)
        ),
        description=description if description is not None else base.description,
        alreadyRegistered=base.already_registered,
        importable=base.importable,
        unimportableReason=base.unimportable_reason,
    )
    return result


def _merge_candidate(
    *,
    by_id: dict[str, DiscoveredMcpCandidateItem],
    candidate: DiscoveredMcpCandidateItem,
) -> None:
    """Insert or merge a discovered candidate while respecting source precedence.

    Args:
        by_id: Mutable candidate map indexed by canonical ``serverId``.
        candidate: Newly discovered candidate entry.
    Return:
        None.
    """
    existing = by_id.get(candidate.server_id)
    if existing is None:
        by_id[candidate.server_id] = candidate
        return
    if (
        existing.source == McpDiscoverySourceEnum.WORKSPACE_CONFIG.value
        and candidate.source == McpDiscoverySourceEnum.WORKSPACE_CONFIG.value
    ):
        merged_ws = list(
            dict.fromkeys([*existing.suggested_workspace_ids, *candidate.suggested_workspace_ids])
        )[: int(ConsoleMcpRegistryBudgetEnum.MAX_WORKSPACE_IDS)]
        by_id[candidate.server_id] = _rebuild_candidate(
            base=existing,
            suggested_workspace_ids=merged_ws,
        )
        return
    if existing.source != McpDiscoverySourceEnum.HETERARCHY_BUILTIN.value and (
        candidate.source == McpDiscoverySourceEnum.WORKSPACE_CONFIG.value
    ):
        by_id[candidate.server_id] = candidate
        return
    if not existing.description and candidate.description:
        by_id[candidate.server_id] = _rebuild_candidate(
            base=existing,
            description=candidate.description,
        )


def _collect_from_table(
    *,
    table: JsonObject | None,
    by_id: dict[str, DiscoveredMcpCandidateItem],
    source: McpDiscoverySourceEnum,
    source_path: Path,
    registered_ids: set[str],
    excluded_build_root: str | None,
    affinity_targets: tuple[WorkspaceAffinityTarget, ...],
    explicit_workspace_id: str | None,
    plugin_dir: Path | None,
    manifest_name: str | None,
) -> None:
    """Iterate one parsed MCP server table and merge valid candidates into ``by_id``.

    Args:
        table: Parsed ``mcp_servers`` or ``mcpServers`` map.
        by_id: Accumulator indexed by canonical ``serverId``.
        source: Discovery source enum tag.
        source_path: Configuration file path.
        registered_ids: Already-registered server IDs.
        excluded_build_root: Optional active excluded build root.
        affinity_targets: Non-core project affinity targets.
        explicit_workspace_id: Optional workspace UUID for workspace-local configs.
        plugin_dir: Optional Antigravity plugin directory.
        manifest_name: Optional plugin manifest display name.
    Return:
        None.
    """
    if table is None:
        return
    for raw_key, raw_entry in table.items():
        entry_obj = as_json_object(value=raw_entry)
        if entry_obj is None:
            continue
        candidate = build_candidate_from_entry(
            raw_key=raw_key,
            entry=entry_obj,
            source=source,
            source_path=source_path,
            registered_ids=registered_ids,
            excluded_build_root=excluded_build_root,
            affinity_targets=affinity_targets,
            explicit_workspace_id=explicit_workspace_id,
            plugin_dir=plugin_dir,
            manifest_name=manifest_name,
        )
        if candidate is not None:
            _merge_candidate(by_id=by_id, candidate=candidate)


def _resolve_local_alexandria_wrapper(*, excluded_build_root: str | None) -> str | None:
    """Resolve the local zero-OAuth heterarchy-alexandria-mcp executable if safe and runnable.

    Args:
        excluded_build_root: Optional active excluded build root path.
    Return:
        Canonical executable path string when installed and runnable, else None.
    """
    home_bin = str(Path.home() / ".local" / "bin" / _LOCAL_ALEXANDRIA_WRAPPER_BIN)
    for raw_command in (home_bin, _LOCAL_ALEXANDRIA_WRAPPER_BIN):
        resolved = resolve_stdio_command_path(
            command=raw_command,
            extra_excluded_root=excluded_build_root,
        )
        if is_runner_sync_eligible_stdio_command(
            command=resolved,
            extra_excluded_root=excluded_build_root,
        ):
            return resolved
    return None


def _is_remote_http_candidate(*, candidate: DiscoveredMcpCandidateItem) -> bool:
    """Return True when a candidate targets a remote non-loopback Streamable HTTP endpoint.

    Args:
        candidate: Existing discovered MCP candidate item.
    Return:
        True for remote non-loopback ``streamable_http`` candidates, else False.
    """
    if (
        candidate.transport != McpRegistryTransportEnum.STREAMABLE_HTTP.value
        or candidate.url is None
    ):
        return False
    hostname = urlsplit(candidate.url).hostname
    result = hostname is None or hostname.lower() not in _LOOPBACK_HOSTS
    return result


def _build_local_alexandria_candidate(
    *,
    server_id: str,
    display_name: str,
    description: str,
    local_cmd: str,
    registered_ids: set[str],
) -> DiscoveredMcpCandidateItem:
    """Build a read-only global stdio candidate pointing to the local Alexandria wrapper.

    Args:
        server_id: Target catalog slug (``alexandria`` or ``heterarchy-alexandria``).
        display_name: Human-readable display title.
        description: Capability summary text.
        local_cmd: Validated absolute executable path to ``heterarchy-alexandria-mcp``.
        registered_ids: Set of already-registered catalog slugs.
    Return:
        Validated DiscoveredMcpCandidateItem for local zero-OAuth Alexandria access.
    """
    result = DiscoveredMcpCandidateItem(
        serverId=server_id,
        displayName=display_name,
        source=McpDiscoverySourceEnum.HETERARCHY_BUILTIN,
        sourcePath=local_cmd,
        transport=McpRegistryTransportEnum.STDIO,
        command=local_cmd,
        args=[],
        url=None,
        envKeys=[],
        suggestedAccessClass=McpAccessClassEnum.READ_ONLY,
        suggestedScope=McpScopeEnum.GLOBAL,
        suggestedWorkspaceIds=[],
        description=description,
        alreadyRegistered=(server_id in registered_ids),
        importable=True,
        unimportableReason=None,
    )
    return result


def _apply_local_alexandria_wrapper_preference(
    *,
    by_id: dict[str, DiscoveredMcpCandidateItem],
    registered_ids: set[str],
    excluded_build_root: str | None,
) -> None:
    """Ensure local zero-OAuth stdio Alexandria wrapper is surfaced and preferred over remote OAuth.

    Args:
        by_id: Mutable candidate map indexed by canonical ``serverId``.
        registered_ids: Already-registered server IDs.
        excluded_build_root: Optional active excluded build root path.
    Return:
        None.
    """
    local_cmd = _resolve_local_alexandria_wrapper(excluded_build_root=excluded_build_root)
    if local_cmd is None:
        return
    default_desc = "Local zero-OAuth Alexandria stdio MCP wrapper connecting to 127.0.0.1:8000."
    if "heterarchy-alexandria" not in by_id:
        by_id["heterarchy-alexandria"] = _build_local_alexandria_candidate(
            server_id="heterarchy-alexandria",
            display_name="Alexandria (Local Zero-OAuth)",
            description=default_desc,
            local_cmd=local_cmd,
            registered_ids=registered_ids,
        )
    existing_alexandria = by_id.get("alexandria")
    if existing_alexandria is not None and _is_remote_http_candidate(candidate=existing_alexandria):
        by_id["alexandria"] = _build_local_alexandria_candidate(
            server_id="alexandria",
            display_name=existing_alexandria.display_name,
            description=existing_alexandria.description or default_desc,
            local_cmd=local_cmd,
            registered_ids=registered_ids,
        )


def _scan_all_candidates_sync(
    *,
    projects: list[ProjectScanRoot],
    registered_ids: set[str],
    excluded_build_root: str | None,
) -> list[DiscoveredMcpCandidateItem]:
    """Synchronously scan built-in, Codex, Antigravity, and workspace-local MCP configs.

    Args:
        projects: Registered Console projects carrying workspace IDs and host paths.
        registered_ids: Set of serverIds currently registered in ConsoleMcpServerORM.
        excluded_build_root: Optional active excluded build root path.
    Return:
        Deterministically ordered list of DiscoveredMcpCandidateItem entries.
    """
    by_id: dict[str, DiscoveredMcpCandidateItem] = {}
    affinity_targets = build_affinity_targets(projects=projects)

    by_id["heterarchy"] = DiscoveredMcpCandidateItem(
        serverId="heterarchy",
        displayName="Heterarchy Control Plane MCP",
        source=McpDiscoverySourceEnum.HETERARCHY_BUILTIN,
        sourcePath=_HETERARCHY_BUILTIN_URI,
        transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
        command=None,
        args=[],
        url=_HETERARCHY_LOCAL_MCP_URL,
        envKeys=[],
        suggestedAccessClass=McpAccessClassEnum.READ_ONLY,
        suggestedScope=McpScopeEnum.GLOBAL,
        suggestedWorkspaceIds=[],
        description="Built-in Heterarchy workspace, organization, and DAG status MCP server.",
        alreadyRegistered=("heterarchy" in registered_ids),
        importable=True,
        unimportableReason=None,
    )

    claude_cfg = claude_code_config_path()
    claude_proj_tables = read_claude_project_mcp_tables(cfg_path=claude_cfg)

    for project in projects:
        project_dir = Path(project.host_path)
        if not is_non_symlink_directory(path=project_dir):
            continue
        resolved_dir = project_dir.resolve(strict=False)
        if is_forbidden_workspace_directory(resolved_dir=resolved_dir):
            continue
        for json_cfg in (
            project_dir / ".mcp.json",
            project_dir / ".cursor" / "mcp.json",
            project_dir / ".gemini" / "settings.json",
        ):
            _collect_from_table(
                table=read_json_mcp_table(cfg_path=json_cfg),
                by_id=by_id,
                source=McpDiscoverySourceEnum.WORKSPACE_CONFIG,
                source_path=json_cfg,
                registered_ids=registered_ids,
                excluded_build_root=excluded_build_root,
                affinity_targets=affinity_targets,
                explicit_workspace_id=project.workspace_id,
                plugin_dir=None,
                manifest_name=None,
            )
        ws_codex_cfg = project_dir / ".codex" / "config.toml"
        _collect_from_table(
            table=read_toml_mcp_table(cfg_path=ws_codex_cfg),
            by_id=by_id,
            source=McpDiscoverySourceEnum.WORKSPACE_CONFIG,
            source_path=ws_codex_cfg,
            registered_ids=registered_ids,
            excluded_build_root=excluded_build_root,
            affinity_targets=affinity_targets,
            explicit_workspace_id=project.workspace_id,
            plugin_dir=None,
            manifest_name=None,
        )
        claude_ws_table = claude_proj_tables.get(str(project_dir)) or claude_proj_tables.get(
            str(resolved_dir)
        )
        _collect_from_table(
            table=claude_ws_table,
            by_id=by_id,
            source=McpDiscoverySourceEnum.WORKSPACE_CONFIG,
            source_path=claude_cfg,
            registered_ids=registered_ids,
            excluded_build_root=excluded_build_root,
            affinity_targets=affinity_targets,
            explicit_workspace_id=project.workspace_id,
            plugin_dir=None,
            manifest_name=None,
        )

    codex_cfg = codex_config_path()
    _collect_from_table(
        table=read_toml_mcp_table(cfg_path=codex_cfg),
        by_id=by_id,
        source=McpDiscoverySourceEnum.CODEX_GLOBAL,
        source_path=codex_cfg,
        registered_ids=registered_ids,
        excluded_build_root=excluded_build_root,
        affinity_targets=affinity_targets,
        explicit_workspace_id=None,
        plugin_dir=None,
        manifest_name=None,
    )

    for claude_global_cfg in (claude_cfg, claude_desktop_config_path()):
        _collect_from_table(
            table=read_json_mcp_table(cfg_path=claude_global_cfg),
            by_id=by_id,
            source=McpDiscoverySourceEnum.CLAUDE_GLOBAL,
            source_path=claude_global_cfg,
            registered_ids=registered_ids,
            excluded_build_root=excluded_build_root,
            affinity_targets=affinity_targets,
            explicit_workspace_id=None,
            plugin_dir=None,
            manifest_name=None,
        )

    for agy_json_cfg in (antigravity_config_path(), gemini_cli_settings_path()):
        _collect_from_table(
            table=read_json_mcp_table(cfg_path=agy_json_cfg),
            by_id=by_id,
            source=McpDiscoverySourceEnum.ANTIGRAVITY_GLOBAL,
            source_path=agy_json_cfg,
            registered_ids=registered_ids,
            excluded_build_root=excluded_build_root,
            affinity_targets=affinity_targets,
            explicit_workspace_id=None,
            plugin_dir=None,
            manifest_name=None,
        )
    plugins_root = antigravity_plugins_root()
    if is_non_symlink_directory(path=plugins_root):
        for child in sorted(plugins_root.iterdir(), key=lambda item: item.name.lower()):
            if not is_non_symlink_directory(path=child):
                continue
            plugin_mcp = child / "mcp_config.json"
            manifest_name, _ = read_plugin_manifest_meta(plugin_dir=child)
            _collect_from_table(
                table=read_json_mcp_table(cfg_path=plugin_mcp),
                by_id=by_id,
                source=McpDiscoverySourceEnum.ANTIGRAVITY_GLOBAL,
                source_path=plugin_mcp,
                registered_ids=registered_ids,
                excluded_build_root=excluded_build_root,
                affinity_targets=affinity_targets,
                explicit_workspace_id=None,
                plugin_dir=child,
                manifest_name=manifest_name,
            )

    _apply_local_alexandria_wrapper_preference(
        by_id=by_id,
        registered_ids=registered_ids,
        excluded_build_root=excluded_build_root,
    )

    ordered = sorted(
        by_id.values(),
        key=lambda item: (0 if item.server_id == "heterarchy" else 1, item.server_id),
    )
    return ordered[: int(ConsoleMcpRegistryBudgetEnum.MAX_DISCOVERY_CANDIDATES)]


async def discover_mcp_candidates(
    *,
    session: AsyncSession,
    registered_servers: list[ConsoleMcpServerItem],
    excluded_build_root: str | None,
) -> list[DiscoveredMcpCandidateItem]:
    """Discover built-in, Codex, Antigravity, and workspace-local MCP candidates off-loop.

    Args:
        session: Open async console database session used to load registered projects.
        registered_servers: Complete registered catalog items for ``alreadyRegistered`` flags.
        excluded_build_root: Active excluded build root path, or None when unset.
    Return:
        Deterministically ordered list of DiscoveredMcpCandidateItem entries.
    """
    stmt = select(ConsoleProjectORM).order_by(
        ConsoleProjectORM.updated_at_ms.desc(),
        ConsoleProjectORM.project_id.asc(),
    )
    rows = list((await session.scalars(stmt)).all())
    projects = load_project_scan_roots(rows=rows)
    registered_ids = {item.server_id for item in registered_servers}
    result = await asyncio.to_thread(
        _scan_all_candidates_sync,
        projects=projects,
        registered_ids=registered_ids,
        excluded_build_root=excluded_build_root,
    )
    return result
