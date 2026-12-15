"""Runner synchronization and executable validation helpers for R2 unified MCP catalog."""

import os
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerMcpHttpServerWireDict,
    RunnerMcpServerWireDict,
    RunnerMcpStdioServerWireDict,
)
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.console.utils import cli_utils
from app.console.utils.runtime_settings_utils import is_under_forbidden_build_root
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import validate_json_object

_FALLBACK_BIN_DIRS: tuple[str, ...] = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
)


def _augmented_executable_search_path() -> str:
    """Build deterministic PATH search string including ~/.local/bin and standard system bins.

    Args:
        None.
    Return:
        Colon-delimited PATH string preserving existing PATH precedence.
    """
    env_path = os.environ.get("PATH", "")
    existing = [segment for segment in env_path.split(os.pathsep) if segment]
    fallbacks = (str(Path.home() / ".local" / "bin"), *_FALLBACK_BIN_DIRS)
    ordered = list(dict.fromkeys([*existing, *fallbacks]))
    result = os.pathsep.join(ordered)
    return result


def is_runner_sync_eligible_stdio_command(
    *,
    command: str,
    extra_excluded_root: str | None = None,
) -> bool:
    """Return True when a stdio command is a clean, runnable executable outside excluded roots.

    Args:
        command: Persisted stdio executable string.
        extra_excluded_root: Optional DB-persisted excluded build root path.
    Return:
        True when Runner's validate_cli_executable_path_with_excluded accepts this binary.
    """
    cleaned = command.strip()
    if not cleaned or cleaned != command:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return False
    candidate = Path(cleaned)
    if not candidate.is_absolute() or ".." in candidate.parts:
        return False
    if is_under_forbidden_build_root(path=candidate, extra_root=extra_excluded_root):
        return False
    try:
        resolved = candidate.resolve(strict=True)
    except OSError, RuntimeError:
        return False
    if is_under_forbidden_build_root(path=resolved, extra_root=extra_excluded_root):
        return False
    result = cli_utils.is_runnable_file(path=resolved) and cli_utils.looks_like_native_or_script(
        path=resolved
    )
    return result


def resolve_stdio_command_path(
    *,
    command: str,
    extra_excluded_root: str | None = None,
) -> str:
    """Resolve bare stdio binary names to an allowed absolute path when present on host.

    Args:
        command: Validated stdio command string.
        extra_excluded_root: Optional DB-persisted excluded build root path.
    Return:
        Resolved absolute executable path when safe and runnable, else original trimmed command.
    """
    cleaned = command.strip()
    if not cleaned or "/" in cleaned:
        return cleaned
    found = shutil.which(cleaned, path=_augmented_executable_search_path())
    if found is None:
        return cleaned
    if is_runner_sync_eligible_stdio_command(
        command=found,
        extra_excluded_root=extra_excluded_root,
    ):
        return found
    return cleaned


def orm_to_mcp_server_item(*, row: ConsoleMcpServerORM) -> ConsoleMcpServerItem:
    """Project one persisted ConsoleMcpServerORM row into a canonical schema item.

    Args:
        row: Persisted database record.
    Return:
        Validated ConsoleMcpServerItem with redacted envKeys and scope bindings.
    """
    raw_scope = row.scope if row.scope else McpScopeEnum.GLOBAL.value
    result = ConsoleMcpServerItem(
        serverId=row.server_id,
        displayName=row.display_name,
        transport=McpRegistryTransportEnum(row.transport),
        command=row.command,
        args=list(row.args_json),
        url=row.url,
        envKeys=list(row.env_keys_json),
        accessClass=McpAccessClassEnum(row.access_class),
        scope=McpScopeEnum(raw_scope),
        workspaceIds=list(row.workspace_ids_json),
        enabled=row.enabled,
        description=row.description,
        updatedAtMs=row.updated_at_ms,
    )
    return result


async def load_ordered_mcp_servers(*, session: AsyncSession) -> list[ConsoleMcpServerItem]:
    """Load all registered unified MCP servers ordered deterministically by server_id.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ConsoleMcpServerItem snapshots.
    """
    stmt = (
        select(ConsoleMcpServerORM)
        .order_by(ConsoleMcpServerORM.server_id.asc())
        .limit(int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS))
    )
    rows = (await session.scalars(stmt)).all()
    result = [orm_to_mcp_server_item(row=row) for row in rows]
    return result


def is_runner_sync_eligible_server(
    *,
    server: ConsoleMcpServerItem,
    excluded_build_root: str | None = None,
) -> bool:
    """Report whether an MCP catalog entry satisfies Runner PUT /v1/cli/config validation.

    Args:
        server: Registered ConsoleMcpServerItem snapshot.
        excluded_build_root: Optional persisted excluded build root path.
    Return:
        True for streamable_http servers with a URL and stdio servers with an allowed binary.
    """
    if server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value:
        return server.url is not None
    if server.transport == McpRegistryTransportEnum.STDIO.value:
        return server.command is not None and is_runner_sync_eligible_stdio_command(
            command=server.command,
            extra_excluded_root=excluded_build_root,
        )
    return False


def build_runner_mcp_servers_payload(
    *,
    servers: list[ConsoleMcpServerItem],
    excluded_build_root: str | None = None,
) -> list[RunnerMcpServerWireDict]:
    """Serialize Runner-eligible catalog servers into Runner McpServerRegistration dicts.

    Args:
        servers: Ordered unified MCP catalog servers.
        excluded_build_root: Optional persisted excluded build root path.
    Return:
        Bounded list of closed RunnerMcpServerWireDict payloads.
    """
    payloads: list[RunnerMcpServerWireDict] = []
    limit = int(ConsoleMcpRegistryBudgetEnum.RUNNER_MAX_MCP_SERVERS)
    for item in servers:
        if len(payloads) >= limit:
            break
        if not is_runner_sync_eligible_server(
            server=item,
            excluded_build_root=excluded_build_root,
        ):
            continue
        workspace_ids_wire: list[JsonValue] = (
            list(item.workspace_ids) if item.scope == McpScopeEnum.WORKSPACE.value else []
        )
        if (
            item.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
            and item.url is not None
        ):
            payloads.append(
                RunnerMcpHttpServerWireDict(
                    server_id=item.server_id,
                    transport="streamable_http",
                    url=item.url,
                    access_class=str(item.access_class),
                    scope=str(item.scope),
                    workspace_ids=workspace_ids_wire,
                    enabled=item.enabled,
                )
            )
        elif item.transport == McpRegistryTransportEnum.STDIO.value and item.command is not None:
            args_wire: list[JsonValue] = list(item.args)
            payloads.append(
                RunnerMcpStdioServerWireDict(
                    server_id=item.server_id,
                    transport="stdio",
                    command=item.command,
                    args=args_wire,
                    access_class=str(item.access_class),
                    scope=str(item.scope),
                    workspace_ids=workspace_ids_wire,
                    enabled=item.enabled,
                )
            )
    return payloads


async def load_runner_sync_mcp_servers(
    *,
    session: AsyncSession,
    excluded_build_root: str | None = None,
) -> list[RunnerMcpServerWireDict]:
    """Load persisted catalog servers formatted for Runner PUT /v1/cli/config sync.

    Args:
        session: Open async console database session.
        excluded_build_root: Optional persisted excluded build root path.
    Return:
        Bounded list of Runner-eligible McpServerRegistration wire objects.
    """
    servers = await load_ordered_mcp_servers(session=session)
    result = build_runner_mcp_servers_payload(
        servers=servers,
        excluded_build_root=excluded_build_root,
    )
    return result


async def reconcile_runner_mcp_config_if_needed(
    *,
    runner_calling: RunnerCalling,
    runner_sync_body: RunnerCliConfigWireDict | None,
) -> None:
    """Best-effort sync persisted MCP servers to Runner PUT /v1/cli/config before run dispatch.

    Args:
        runner_calling: Shared heterarchy-runner JSON caller.
        runner_sync_body: Pre-built CLI/MCP config body when active MCP servers exist, else None.
    Return:
        None.
    """
    if runner_sync_body is None:
        return
    try:
        await runner_calling.update_cli_config(body=validate_json_object(value=runner_sync_body))
    except BaseExcept:
        return
