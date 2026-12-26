"""Runner synchronization and executable validation helpers for R2 unified MCP catalog."""

import hashlib
import ipaddress
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerMcpHttpServerWireDict,
    RunnerMcpPinnedToolWireDict,
    RunnerMcpServerWireDict,
    RunnerMcpStdioServerWireDict,
)
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpServerItem,
    McpPinnedToolSchema,
)
from app.console.utils import cli_utils
from app.console.utils.runtime_settings_utils import is_under_forbidden_build_root
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpRunnerSyncStatusEnum,
    McpScopeEnum,
    McpToolAccessEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import validate_json_object

_FALLBACK_BIN_DIRS: tuple[str, ...] = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
)


class RunnerMcpConfigPendingError(BaseExcept):
    """Pre-dispatch failure when the current Gateway MCP snapshot is unconfirmed."""

    def __init__(self) -> None:
        """Build a retryable 503 error without exposing Runner response details.

        Args:
            None.
        Return:
            None.
        """
        super().__init__(
            status_code=503,
            code="RUNNER_MCP_CONFIG_PENDING",
            message="Runner MCP configuration is not confirmed. No execution was dispatched.",
            retryable=True,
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
        pinnedTools=[
            McpPinnedToolSchema.model_validate(
                {
                    "toolName": item["tool_name"],
                    "inputSchemaHash": item["input_schema_hash"],
                    "access": item["access"],
                }
            )
            for item in row.pinned_tools_json
        ],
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


def is_forbidden_gateway_admin_mcp_url(*, url: str) -> bool:
    """Return True when a URL targets Heterarchy's internal gateway control MCP (port 7979 /mcp).

    Mirrors ``heterarchy-runner-core/src/mcp_acl.rs::is_forbidden_gateway_admin_mcp_url`` so
    Gateway never syncs or launches worker CLI mounts pointing back at its own admin endpoint.

    Args:
        url: Raw streamable_http MCP endpoint URL.
    Return:
        True for loopback/unspecified HTTP(S) URLs on port 7979 targeting ``/mcp`` or ``/mcp/*``.
    """
    trimmed = url.strip()
    try:
        parsed = urlsplit(trimmed)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path != "/mcp" and not parsed.path.startswith("/mcp/"):
        return False
    if port != 7979:
        return False
    hostname = parsed.hostname
    if not hostname:
        return False
    if hostname.rstrip(".").lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    canonical = (
        addr.ipv4_mapped
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None
        else addr
    )
    result = canonical.is_loopback or canonical.is_unspecified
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
        True for non-admin streamable_http servers with a URL and stdio servers with an allowed
        binary.
    """
    if server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value:
        return server.url is not None and not is_forbidden_gateway_admin_mcp_url(url=server.url)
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
            payload = RunnerMcpHttpServerWireDict(
                server_id=item.server_id,
                transport="streamable_http",
                url=item.url,
                access_class=str(item.access_class),
                scope=str(item.scope),
                workspace_ids=workspace_ids_wire,
                enabled=item.enabled,
            )
            if item.pinned_tools:
                payload["pinned_tools"] = [
                    RunnerMcpPinnedToolWireDict(
                        tool_name=pin.tool_name,
                        input_schema_hash=pin.input_schema_hash,
                        access=pin.access,
                    )
                    for pin in item.pinned_tools
                ]
            payloads.append(payload)
        elif item.transport == McpRegistryTransportEnum.STDIO.value and item.command is not None:
            args_wire: list[JsonValue] = list(item.args)
            payload = RunnerMcpStdioServerWireDict(
                server_id=item.server_id,
                transport="stdio",
                command=item.command,
                args=args_wire,
                access_class=str(item.access_class),
                scope=str(item.scope),
                workspace_ids=workspace_ids_wire,
                enabled=item.enabled,
            )
            if item.pinned_tools:
                payload["pinned_tools"] = [
                    RunnerMcpPinnedToolWireDict(
                        tool_name=pin.tool_name,
                        input_schema_hash=pin.input_schema_hash,
                        access=pin.access,
                    )
                    for pin in item.pinned_tools
                ]
            payloads.append(payload)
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


def _runner_mcp_server_snapshot(*, value: JsonValue) -> str | None:
    """Normalize only Gateway-owned MCP config fields from a Runner response."""
    if not isinstance(value, dict):
        return None
    server_id = value.get("server_id")
    transport = value.get("transport")
    access_class = value.get("access_class")
    scope = value.get("scope")
    enabled = value.get("enabled")
    workspace_ids = value.get("workspace_ids", [])
    pinned_tools = value.get("pinned_tools", [])
    if not isinstance(server_id, str) or not isinstance(transport, str):
        return None
    if not isinstance(access_class, str) or not isinstance(scope, str):
        return None
    if not isinstance(enabled, bool):
        return None
    if not isinstance(workspace_ids, list) or not all(
        isinstance(workspace_id, str) for workspace_id in workspace_ids
    ):
        return None
    if not isinstance(pinned_tools, list) or value.get("env", {}) not in ({}, None):
        return None
    normalized_pins: list[JsonValue] = []
    for pin in pinned_tools:
        if not isinstance(pin, dict):
            return None
        tool_name = pin.get("tool_name")
        schema_hash = pin.get("input_schema_hash")
        access = pin.get("access")
        if (
            not isinstance(tool_name, str)
            or not isinstance(schema_hash, str)
            or not isinstance(access, str)
            or access not in (McpToolAccessEnum.READ.value, McpToolAccessEnum.WRITE.value)
        ):
            return None
        normalized_pins.append(
            {
                "tool_name": tool_name,
                "input_schema_hash": schema_hash.lower(),
                "access": access,
            }
        )
    normalized_pins.sort(
        key=lambda item: str(item.get("tool_name")) if isinstance(item, dict) else ""
    )
    normalized: JsonObject = {
        "server_id": server_id,
        "transport": transport,
        "access_class": access_class,
        "scope": scope,
        "workspace_ids": workspace_ids,
        "enabled": enabled,
        "pinned_tools": normalized_pins,
    }
    if transport == McpRegistryTransportEnum.STDIO.value:
        command = value.get("command")
        args = value.get("args", [])
        if (
            not isinstance(command, str)
            or not isinstance(args, list)
            or not all(isinstance(arg, str) for arg in args)
        ):
            return None
        normalized["command"] = str(Path(command).resolve())
        normalized["args"] = args
    elif transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value:
        url = value.get("url")
        if not isinstance(url, str):
            return None
        normalized["url"] = url
    else:
        return None
    result = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return result


def runner_mcp_config_matches(*, expected: list[JsonValue], payload: JsonValue) -> bool:
    """Check Runner's echoed effective config against the Gateway-owned MCP snapshot."""
    if not isinstance(payload, dict):
        return False
    observed = payload.get("mcp_servers", [])
    if not isinstance(observed, list) or len(observed) != len(expected):
        return False
    expected_hash = runner_mcp_config_snapshot_hash(servers=expected)
    observed_hash = runner_mcp_config_snapshot_hash(servers=observed)
    result = expected_hash is not None and expected_hash == observed_hash
    return result


def runner_mcp_config_snapshot_hash(*, servers: list[JsonValue]) -> str | None:
    """Hash the full Gateway-owned Runner MCP payload, including disabled entries."""
    snapshots = [_runner_mcp_server_snapshot(value=item) for item in servers]
    if any(item is None for item in snapshots):
        return None
    normalized = [item for item in snapshots if item is not None]
    canonical = json.dumps(sorted(normalized), separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    result = f"sha256:{digest}"
    return result


async def push_runner_mcp_config(
    *,
    runner_calling: RunnerCalling,
    runner_sync_body: RunnerCliConfigWireDict,
) -> bool:
    """Push one idempotent config snapshot and verify Runner's echoed MCP state."""
    try:
        exchange = await runner_calling.update_cli_config(
            body=validate_json_object(value=runner_sync_body)
        )
    except BaseExcept:
        return False
    expected = runner_sync_body.get("mcp_servers")
    if not is_http_2xx_success(status_code=exchange.status_code) or not isinstance(expected, list):
        return False
    result = runner_mcp_config_matches(expected=expected, payload=exchange.payload)
    return result


async def reconcile_runner_mcp_config_if_needed(
    *,
    runner_calling: RunnerCalling,
    runner_sync_body: RunnerCliConfigWireDict | None,
) -> McpRunnerSyncStatusEnum:
    """Apply the persisted MCP snapshot before dispatch and report its effective state.

    Args:
        runner_calling: Shared heterarchy-runner JSON caller.
        runner_sync_body: Pre-built CLI/MCP config body containing the full MCP snapshot.
    Return:
        APPLIED only when Runner echoed the same MCP snapshot, otherwise PENDING.
    """
    if runner_sync_body is None:
        return McpRunnerSyncStatusEnum.PENDING
    applied = await push_runner_mcp_config(
        runner_calling=runner_calling,
        runner_sync_body=runner_sync_body,
    )
    result = McpRunnerSyncStatusEnum.APPLIED if applied else McpRunnerSyncStatusEnum.PENDING
    return result


def require_runner_mcp_config_applied(*, sync_status: McpRunnerSyncStatusEnum) -> None:
    """Reject execution when Runner has not confirmed the current Gateway MCP snapshot."""
    if sync_status != McpRunnerSyncStatusEnum.APPLIED:
        raise RunnerMcpConfigPendingError()
