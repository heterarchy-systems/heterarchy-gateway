"""Enrichment helpers attaching live HTTPS MCP reachability status to chat and CEO receipts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from app.console.application.inner_dto.console_chat_dto import RunnerChatResult
from app.console.application.inner_dto.types.console_wire_types import RunnerCliConfigWireDict
from app.console.application.mcp_registry.console_mcp_https_probe import (
    HttpsMcpProbeResult,
    is_remote_https_mcp_url,
    probe_https_mcp_server,
)
from app.console.schema.common.console_mcp_receipt_schema import (
    MountedMcpExecutionSummarySchema,
    MountedMcpReceiptItemSchema,
    RunMcpExecutionReceiptSchema,
)
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
)


def extract_remote_https_mcp_urls(
    *,
    runner_sync_body: RunnerCliConfigWireDict | None,
) -> dict[str, str]:
    """Extract registered ``streamable_http`` ``https://`` URLs from a prepared Runner sync body.

    Args:
        runner_sync_body: Prepared Runner CLI/MCP configuration snapshot or None.
    Return:
        Mapping of ``server_id -> normalized https:// url`` for remote Streamable HTTP servers.
    """
    urls: dict[str, str] = {}
    raw_servers = runner_sync_body.get("mcp_servers") if runner_sync_body is not None else None
    if not isinstance(raw_servers, list):
        return urls
    for entry in raw_servers:
        obj = as_json_object(value=entry)
        if obj is None:
            continue
        server_id = optional_non_empty_str(value=obj.get("server_id"))
        transport = optional_non_empty_str(value=obj.get("transport"))
        url = optional_non_empty_str(value=obj.get("url"))
        if (
            server_id is not None
            and transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
            and is_remote_https_mcp_url(url=url)
            and url is not None
        ):
            urls[server_id] = url
    return urls


def _apply_probe_to_receipt_item(
    *,
    item: MountedMcpReceiptItemSchema,
    probe: HttpsMcpProbeResult,
) -> MountedMcpReceiptItemSchema:
    """Enrich one unbridged HTTPS MountedMcpReceiptItemSchema with reachability probe findings.

    Args:
        item: Base receipt item emitted on Runner SSE ``started`` frame.
        probe: Remote HTTPS reachability probe outcome.
    Return:
        Strictly validated enriched MountedMcpReceiptItemSchema.
    """
    enriched = MountedMcpReceiptItemSchema(
        server_id=item.server_id,
        transport=item.transport,
        access_class=McpAccessClassEnum(item.access_class),
        read_only_tools=item.read_only_tools,
        bridged=item.bridged,
        warm_running=item.warm_running,
        initialized=item.initialized or probe.initialized,
        tools_count=item.tools_count if item.tools_count is not None else probe.tools_count,
        available_tools=list(item.available_tools or probe.available_tools),
        last_error=item.last_error if probe.healthy else probe.detail,
    )
    return enriched


async def enrich_mounted_mcp_receipt_items(
    *,
    items: list[MountedMcpReceiptItemSchema],
    https_urls_by_server_id: Mapping[str, str],
) -> list[MountedMcpReceiptItemSchema]:
    """Enrich unbridged HTTPS streamable_http mounted server items via cached reachability probe.

    Args:
        items: Validated MountedMcpReceiptItemSchema entries from Runner ``started`` event.
        https_urls_by_server_id: Registered ``server_id -> https:// url`` map from catalog sync.
    Return:
        Ordered list of MountedMcpReceiptItemSchema entries with live HTTPS reachability status.
    """
    if not items or not https_urls_by_server_id:
        unchanged = list(items)
        return unchanged
    enriched_items: list[MountedMcpReceiptItemSchema] = []
    for item in items:
        target_url = https_urls_by_server_id.get(item.server_id)
        should_probe = (
            not item.bridged
            and item.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
            and not item.initialized
            and item.last_error is None
            and is_remote_https_mcp_url(url=target_url)
        )
        if should_probe and target_url is not None:
            probe = await probe_https_mcp_server(url=target_url)
            enriched_items.append(_apply_probe_to_receipt_item(item=item, probe=probe))
        else:
            enriched_items.append(item)
    return enriched_items


def _apply_probe_to_execution_summary(
    *,
    summary: MountedMcpExecutionSummarySchema,
    probe: HttpsMcpProbeResult,
) -> MountedMcpExecutionSummarySchema:
    """Enrich one unbridged HTTPS MountedMcpExecutionSummarySchema with probe findings.

    Args:
        summary: Base per-server execution summary from Runner ``mcp_receipt.servers``.
        probe: Remote HTTPS reachability probe outcome.
    Return:
        Strictly validated enriched MountedMcpExecutionSummarySchema.
    """
    enriched = MountedMcpExecutionSummarySchema(
        server_id=summary.server_id,
        transport=summary.transport,
        access_class=McpAccessClassEnum(summary.access_class),
        read_only_tools=summary.read_only_tools,
        bridged=summary.bridged,
        warm_running=summary.warm_running,
        initialized=summary.initialized or probe.initialized,
        tools_count=summary.tools_count if summary.tools_count is not None else probe.tools_count,
        available_tools=list(summary.available_tools or probe.available_tools),
        last_error=summary.last_error if probe.healthy else probe.detail,
        tool_calls_ok=summary.tool_calls_ok,
        tool_calls_failed=summary.tool_calls_failed,
        tools_called=list(summary.tools_called),
    )
    return enriched


async def enrich_run_mcp_execution_receipt(
    *,
    receipt: RunMcpExecutionReceiptSchema,
    https_urls_by_server_id: Mapping[str, str],
) -> RunMcpExecutionReceiptSchema:
    """Enrich unbridged HTTPS servers inside ``RunMcpExecutionReceiptSchema`` with probe results.

    Args:
        receipt: Verified per-run MCP execution receipt from Runner.
        https_urls_by_server_id: Registered ``server_id -> https:// url`` map from catalog sync.
    Return:
        Enriched RunMcpExecutionReceiptSchema.
    """
    if not receipt.servers or not https_urls_by_server_id:
        return receipt
    enriched_servers: list[MountedMcpExecutionSummarySchema] = []
    for summary in receipt.servers:
        target_url = https_urls_by_server_id.get(summary.server_id)
        should_probe = (
            not summary.bridged
            and summary.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
            and not summary.initialized
            and summary.last_error is None
            and summary.tool_calls_ok == 0
            and is_remote_https_mcp_url(url=target_url)
        )
        if should_probe and target_url is not None:
            probe = await probe_https_mcp_server(url=target_url)
            enriched_servers.append(_apply_probe_to_execution_summary(summary=summary, probe=probe))
        else:
            enriched_servers.append(summary)
    result = RunMcpExecutionReceiptSchema(servers=enriched_servers)
    return result


async def enrich_runner_chat_result_mcp_receipt(
    *,
    runner_result: RunnerChatResult,
    runner_sync_body: RunnerCliConfigWireDict | None,
) -> RunnerChatResult:
    """Return a RunnerChatResult whose ``mcp_receipt`` includes remote HTTPS reachability status.

    Args:
        runner_result: Parsed RunnerChatResult from blocking or streaming Runner execution.
        runner_sync_body: Prepared Runner CLI/MCP sync body supplying registered HTTPS URLs.
    Return:
        RunnerChatResult carrying the enriched ``mcp_receipt`` when applicable.
    """
    if runner_result.mcp_receipt is None:
        return runner_result
    https_urls = extract_remote_https_mcp_urls(runner_sync_body=runner_sync_body)
    if not https_urls:
        return runner_result
    enriched_receipt = await enrich_run_mcp_execution_receipt(
        receipt=runner_result.mcp_receipt,
        https_urls_by_server_id=https_urls,
    )
    result = replace(runner_result, mcp_receipt=enriched_receipt)
    return result
