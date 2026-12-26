"""Auto-syncing concurrent batch preflight probe across registered unified MCP servers."""

import asyncio
import re

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_https_probe import (
    is_remote_https_mcp_url,
    map_https_probe_to_diagnostic_status,
    probe_https_mcp_server,
)
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    resolve_canonical_mcp_workspace_id,
)
from app.console.application.mcp_registry.console_mcp_registry_app import (
    best_effort_sync_runner_mcp_servers,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    is_forbidden_gateway_admin_mcp_url,
    is_runner_sync_eligible_stdio_command,
    load_ordered_mcp_servers,
)
from app.console.application.runtime.console_runtime_settings_app import (
    load_stored_excluded_build_root,
)
from app.console.schema.mcp_registry.console_mcp_cli_sync_schema import (
    McpRegistryPreflightRequest,
    McpRegistryPreflightResponse,
    McpServerPreflightItem,
)
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    first_non_empty_str,
    optional_non_empty_str,
)
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpDiagnosticProbeStatusEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.upstream_exchange import UpstreamExchangePolicy

_PREFLIGHT_CONCURRENCY = 6
_PREFLIGHT_MAX_TOOL_NAMES = 64
_PREFLIGHT_DETAIL_MAX_CHARS = 240
_PREFLIGHT_PROBE_MAX_BYTES = 1_048_576
_PREFLIGHT_PROBE_TIMEOUT_SECONDS = 12.0
_BEARER_TOKEN_PATTERN = re.compile(r"(?i)\bBearer\s+\S+")
_CONTROL_CHARS_PATTERN = re.compile(r"[\x00-\x1f\x7f]+")

_OUT_OF_SCOPE_DETAIL = "현재 폴더 적용 범위 밖입니다."
_FORBIDDEN_ADMIN_DETAIL = "Heterarchy 제어 평면 MCP (호스트 CLI 전용)"
_INELIGIBLE_STDIO_DETAIL = "실행 파일을 찾을 수 없거나 허용되지 않은 경로입니다."
_UNREGISTERED_DETAIL = "등록되지 않은 MCP 서버입니다."
_DEFAULT_UNAVAILABLE_DETAIL = "MCP 서버 응답 없음 (대상 앱 또는 프로세스를 확인하세요)"


def _sanitize_preflight_detail(*, raw: str | None) -> str | None:
    """Redact bearer tokens, flatten control characters, and bound diagnostic detail length.

    Args:
        raw: Optional diagnostic string returned by Runner or HTTPS probe.
    Return:
        Sanitized single-line string up to 240 chars, or None when blank.
    """
    if raw is None:
        return None
    redacted = _BEARER_TOKEN_PATTERN.sub("Bearer [REDACTED]", raw)
    cleaned = _CONTROL_CHARS_PATTERN.sub(" ", redacted).strip()
    if not cleaned:
        return None
    result = cleaned[:_PREFLIGHT_DETAIL_MAX_CHARS]
    return result


def _is_in_workspace_scope(
    *,
    server: ConsoleMcpServerItem,
    workspace_id_str: str | None,
) -> bool:
    """Check whether one registered server is applicable to ``workspace_id_str``.

    Args:
        server: Registered ConsoleMcpServerItem snapshot.
        workspace_id_str: Canonical lowercase target workspace UUID or None.
    Return:
        True for global servers or workspace servers bound to ``workspace_id_str``.
    """
    if server.scope == McpScopeEnum.GLOBAL.value:
        return True
    if workspace_id_str is None:
        return False
    normalized_bound = {entry.strip().lower() for entry in server.workspace_ids}
    result = workspace_id_str in normalized_bound
    return result


def _extract_runner_tool_names(*, payload: JsonObject) -> list[str]:
    """Extract up to 64 unique non-empty tool names from a Runner probe JSON object.

    Args:
        payload: Decoded JSON object returned by Runner ``POST /v1/mcp/servers/{id}/probe``.
    Return:
        Bounded ordered list of unique discovered tool names.
    """
    seen: set[str] = set()
    names: list[str] = []
    raw_names = as_json_array(value=payload.get("tool_names"))
    if raw_names is not None:
        for item in raw_names:
            cleaned = optional_non_empty_str(value=item)
            if cleaned is not None and cleaned not in seen:
                seen.add(cleaned)
                names.append(cleaned)
                if len(names) >= _PREFLIGHT_MAX_TOOL_NAMES:
                    return names
    if names:
        return names
    raw_schemas = as_json_array(value=payload.get("tool_schemas"))
    if raw_schemas is not None:
        for entry in raw_schemas:
            entry_obj = as_json_object(value=entry)
            cleaned = (
                optional_non_empty_str(value=entry_obj.get("tool_name"))
                if entry_obj is not None
                else None
            )
            if cleaned is not None and cleaned not in seen:
                seen.add(cleaned)
                names.append(cleaned)
                if len(names) >= _PREFLIGHT_MAX_TOOL_NAMES:
                    return names
    return names


async def _probe_bridged_runner_server(
    *,
    runner_calling: RunnerCalling,
    server: ConsoleMcpServerItem,
) -> McpServerPreflightItem:
    """Probe one bridged stdio or loopback HTTP MCP server through Runner.

    Args:
        runner_calling: Pooled local heterarchy-runner JSON caller.
        server: Enabled, in-scope, Runner-eligible bridged MCP server item.
    Return:
        Validated McpServerPreflightItem with live tool names or sanitized failure detail.
    """
    try:
        exchange = await runner_calling.execute_json_exchange(
            method="POST",
            path=f"/v1/mcp/servers/{server.server_id}/probe",
            policy=UpstreamExchangePolicy(
                max_response_bytes=_PREFLIGHT_PROBE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=_PREFLIGHT_PROBE_TIMEOUT_SECONDS,
                unbounded_read_timeout=False,
            ),
        )
    except BaseExcept as error:
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.UNAVAILABLE,
            toolsCount=None,
            toolNames=[],
            detail=_sanitize_preflight_detail(raw=error.message) or _DEFAULT_UNAVAILABLE_DETAIL,
        )

    payload = as_json_object(value=exchange.payload)
    if payload is None:
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.UNAVAILABLE,
            toolsCount=None,
            toolNames=[],
            detail=_DEFAULT_UNAVAILABLE_DETAIL,
        )

    raw_detail = first_non_empty_str(values=(payload.get("detail"), payload.get("message")))
    sanitized_detail = _sanitize_preflight_detail(raw=raw_detail)
    healthy = payload.get("healthy") is True
    initialized = payload.get("initialized") is True
    raw_tools_count = payload.get("tools_count")
    tools_count = (
        raw_tools_count
        if isinstance(raw_tools_count, int)
        and not isinstance(raw_tools_count, bool)
        and raw_tools_count >= 0
        else None
    )
    tool_names = _extract_runner_tool_names(payload=payload)

    if (
        is_http_2xx_success(status_code=exchange.status_code)
        and healthy
        and initialized
        and tools_count is not None
        and tools_count > 0
    ):
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.READY,
            toolsCount=tools_count,
            toolNames=tool_names,
            detail=None,
        )

    if raw_detail is not None and raw_detail.strip().startswith("auth_pending:"):
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.AUTH_PENDING,
            toolsCount=None,
            toolNames=[],
            detail=sanitized_detail,
        )

    return McpServerPreflightItem(
        serverId=server.server_id,
        status=McpDiagnosticProbeStatusEnum.UNAVAILABLE,
        toolsCount=None,
        toolNames=[],
        detail=sanitized_detail or _DEFAULT_UNAVAILABLE_DETAIL,
    )


async def _probe_single_server(
    *,
    server: ConsoleMcpServerItem,
    workspace_id_str: str | None,
    excluded_build_root: str | None,
    runner_calling: RunnerCalling,
) -> McpServerPreflightItem:
    """Classify and live-probe one registered MCP server under all preflight rules.

    Args:
        server: Registered ConsoleMcpServerItem snapshot.
        workspace_id_str: Canonical lowercase target workspace UUID or None.
        excluded_build_root: Active excluded build root path or None.
        runner_calling: Pooled local heterarchy-runner JSON caller.
    Return:
        Validated McpServerPreflightItem describing live reachability and tools.
    """
    if not server.enabled:
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.DISABLED,
            toolsCount=None,
            toolNames=[],
            detail=None,
        )
    if not _is_in_workspace_scope(server=server, workspace_id_str=workspace_id_str):
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.NOT_SYNCED,
            toolsCount=None,
            toolNames=[],
            detail=_OUT_OF_SCOPE_DETAIL,
        )
    if (
        server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and server.url is not None
        and is_forbidden_gateway_admin_mcp_url(url=server.url)
    ):
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.UNVERIFIED,
            toolsCount=None,
            toolNames=[],
            detail=_FORBIDDEN_ADMIN_DETAIL,
        )
    if server.transport == McpRegistryTransportEnum.STDIO.value and (
        server.command is None
        or not is_runner_sync_eligible_stdio_command(
            command=server.command,
            extra_excluded_root=excluded_build_root,
        )
    ):
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=McpDiagnosticProbeStatusEnum.UNAVAILABLE,
            toolsCount=None,
            toolNames=[],
            detail=_INELIGIBLE_STDIO_DETAIL,
        )
    if (
        server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and is_remote_https_mcp_url(url=server.url)
        and server.url is not None
    ):
        probe = await probe_https_mcp_server(url=server.url)
        probe_status, tools_count = map_https_probe_to_diagnostic_status(probe=probe)
        is_ready = probe_status == McpDiagnosticProbeStatusEnum.READY
        return McpServerPreflightItem(
            serverId=server.server_id,
            status=probe_status,
            toolsCount=tools_count if is_ready else None,
            toolNames=list(probe.tool_names) if is_ready else [],
            detail=None if is_ready else _sanitize_preflight_detail(raw=probe.detail),
        )
    result = await _probe_bridged_runner_server(runner_calling=runner_calling, server=server)
    return result


async def run_mcp_registry_preflight(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    request: McpRegistryPreflightRequest,
) -> McpRegistryPreflightResponse:
    """Reconcile Runner MCP config and run bounded concurrent live preflight probes.

    Args:
        session: Open async console database session.
        runner_calling: Pooled local heterarchy-runner JSON caller.
        request: Optional target workspaceId and explicit serverIds filter.
    Return:
        McpRegistryPreflightResponse with Runner sync status and ordered per-server items.
    """
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    all_servers = await load_ordered_mcp_servers(session=session)
    raw_ws = str(request.workspace_id) if request.workspace_id is not None else None
    workspace_id_str = await resolve_canonical_mcp_workspace_id(
        session=session,
        workspace_id=raw_ws,
    )
    runner_sync_status, _snapshot_hash = await best_effort_sync_runner_mcp_servers(
        session=session,
        runner_calling=runner_calling,
        excluded_build_root=excluded_build_root,
    )

    by_id = {item.server_id: item for item in all_servers}
    targets: list[tuple[str, ConsoleMcpServerItem | None]]
    if request.server_ids is not None:
        unique_ids = list(dict.fromkeys(request.server_ids))
        targets = [(sid, by_id.get(sid)) for sid in unique_ids]
    else:
        targets = [
            (item.server_id, item)
            for item in all_servers
            if _is_in_workspace_scope(server=item, workspace_id_str=workspace_id_str)
        ]

    if not targets:
        empty_response = McpRegistryPreflightResponse(
            runnerSyncStatus=runner_sync_status,
            items=[],
        )
        return empty_response

    semaphore = asyncio.Semaphore(_PREFLIGHT_CONCURRENCY)
    slot_results: list[McpServerPreflightItem | None] = [None] * len(targets)
    next_index = 0

    async def _worker() -> None:
        """Consume target slots sequentially within one bounded TaskGroup worker.

        Args:
            None.
        Return:
            None.
        """
        nonlocal next_index
        while next_index < len(targets):
            idx = next_index
            next_index += 1
            server_id, server = targets[idx]
            async with semaphore:
                if server is None:
                    slot_results[idx] = McpServerPreflightItem(
                        serverId=server_id,
                        status=McpDiagnosticProbeStatusEnum.NOT_SYNCED,
                        toolsCount=None,
                        toolNames=[],
                        detail=_UNREGISTERED_DETAIL,
                    )
                else:
                    slot_results[idx] = await _probe_single_server(
                        server=server,
                        workspace_id_str=workspace_id_str,
                        excluded_build_root=excluded_build_root,
                        runner_calling=runner_calling,
                    )

    worker_count = min(_PREFLIGHT_CONCURRENCY, len(targets))
    async with asyncio.TaskGroup() as task_group:
        for _ in range(worker_count):
            task_group.create_task(_worker())

    completed_items = [item for item in slot_results if item is not None]
    result = McpRegistryPreflightResponse(
        runnerSyncStatus=runner_sync_status,
        items=completed_items,
    )
    return result
