"""Lightweight TTL-cached reachability probe for remote HTTPS Streamable HTTP MCP servers."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import httpx
from fastapi import status

from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    bounded_optional_str,
    optional_non_empty_str,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpDiagnosticProbeStatusEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json

_HTTPS_PROBE_TIMEOUT_SECONDS = 2.5
_HTTPS_PROBE_CACHE_TTL_SECONDS = 15.0
_HTTPS_PROBE_CACHE_MAX_ENTRIES = 128
_HTTPS_PROBE_MAX_RESPONSE_BYTES = 262_144
_HTTPS_PROBE_MAX_TOOLS = 128
_HTTPS_PROBE_MAX_TOOL_NAMES = 64
_HTTPS_PROBE_TOOL_NAME_LIMIT = 160
_AUTH_REQUIRED_DETAIL = "원격 MCP 서버 응답 확인 (HTTP 401/403 · CLI OAuth 인증 필요)"
_NETWORK_ERROR_DETAIL = "원격 MCP 서버 연결 시간 초과 또는 네트워크 오류"
_BASE_PROBE_HEADERS: dict[str, str] = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
_INITIALIZE_REQUEST_BODY: JsonObject = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "heterarchy-gateway-probe", "version": "1.0.0"},
    },
}
_TOOLS_LIST_REQUEST_BODY: JsonObject = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/list",
    "params": {},
}


@dataclass(frozen=True, slots=True, kw_only=True)
class HttpsMcpProbeResult:
    """Outcome of one non-mutating remote HTTPS Streamable HTTP MCP reachability probe."""

    healthy: bool
    initialized: bool
    status_code: int | None
    detail: str | None
    tools_count: int | None
    available_tools: tuple[str, ...]
    tool_names: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class _CachedHttpsProbeEntry:
    """One TTL-bounded cached probe outcome keyed by normalized HTTPS URL."""

    expires_at_monotonic: float
    result: HttpsMcpProbeResult


_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_CACHE: dict[str, _CachedHttpsProbeEntry] = {}


def clear_https_mcp_probe_cache() -> None:
    """Clear all cached remote HTTPS MCP reachability probe results.

    Args:
        None.
    Return:
        None.
    """
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.clear()


def is_remote_https_mcp_url(*, url: str | None) -> bool:
    """Report whether an MCP URL targets a remote HTTPS endpoint.

    Args:
        url: Optional Streamable HTTP MCP endpoint URL.
    Return:
        True when url is non-empty and starts with ``https://``.
    """
    result = url is not None and url.strip().startswith("https://")
    return result


def _read_cached_probe(
    *,
    normalized_url: str,
    now_monotonic: float,
) -> HttpsMcpProbeResult | None:
    """Look up a non-expired cached HTTPS probe result for ``normalized_url``.

    Args:
        normalized_url: Trimmed HTTPS endpoint URL key.
        now_monotonic: Current monotonic clock timestamp in seconds.
    Return:
        Cached HttpsMcpProbeResult when fresh, otherwise None.
    """
    with _PROBE_CACHE_LOCK:
        entry = _PROBE_CACHE.get(normalized_url)
        if entry is None:
            return None
        if entry.expires_at_monotonic <= now_monotonic:
            _PROBE_CACHE.pop(normalized_url, None)
            return None
        cached = entry.result
    return cached


def _store_cached_probe(
    *,
    normalized_url: str,
    probe: HttpsMcpProbeResult,
    now_monotonic: float,
) -> None:
    """Store one HTTPS probe outcome in the bounded 15-second TTL cache.

    Args:
        normalized_url: Trimmed HTTPS endpoint URL key.
        probe: Completed HttpsMcpProbeResult to cache.
        now_monotonic: Current monotonic clock timestamp in seconds.
    Return:
        None.
    """
    with _PROBE_CACHE_LOCK:
        if len(_PROBE_CACHE) >= _HTTPS_PROBE_CACHE_MAX_ENTRIES:
            expired = [
                k for k, v in _PROBE_CACHE.items() if v.expires_at_monotonic <= now_monotonic
            ]
            for key in expired:
                _PROBE_CACHE.pop(key, None)
        if len(_PROBE_CACHE) >= _HTTPS_PROBE_CACHE_MAX_ENTRIES:
            _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)), None)
        _PROBE_CACHE[normalized_url] = _CachedHttpsProbeEntry(
            expires_at_monotonic=now_monotonic + _HTTPS_PROBE_CACHE_TTL_SECONDS,
            result=probe,
        )


def _build_https_probe_client(*, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    """Create a bounded non-redirecting AsyncClient for remote HTTPS MCP probes.

    Args:
        transport: Optional httpx transport override used by deterministic unit tests.
    Return:
        Configured httpx.AsyncClient enforcing 2.5s timeout and no redirects.
    """
    client = httpx.AsyncClient(
        timeout=_HTTPS_PROBE_TIMEOUT_SECONDS,
        follow_redirects=False,
        transport=transport,
    )
    return client


async def _read_bounded_probe_body(*, response: httpx.Response) -> bytes:
    """Read at most 256 KiB from an open streaming HTTPS probe response.

    Args:
        response: Open streaming httpx.Response from remote MCP endpoint.
    Return:
        Bounded response payload bytes.
    """
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        remaining = _HTTPS_PROBE_MAX_RESPONSE_BYTES - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
        if len(buf) >= _HTTPS_PROBE_MAX_RESPONSE_BYTES:
            break
    result = bytes(buf)
    return result


def _decode_json_object_bytes(*, payload: bytes) -> JsonObject | None:
    """Decode UTF-8 JSON bytes into a JsonObject or return None on error.

    Args:
        payload: Raw UTF-8 JSON bytes.
    Return:
        Decoded JsonObject mapping or None.
    """
    try:
        decoded: JsonValue = decode_json(payload=payload)
    except ValueError:
        return None
    result = as_json_object(value=decoded)
    return result


def _extract_sse_json_payload(*, text: str) -> JsonObject | None:
    """Extract the first valid JSON-RPC object from a Streamable HTTP SSE body.

    Args:
        text: Decoded UTF-8 response body with ``text/event-stream`` framing.
    Return:
        First decoded JSON object carried in ``data:`` lines, or None.
    """
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
        elif not line and data_lines:
            candidate = "\n".join(data_lines).encode("utf-8")
            data_lines.clear()
            decoded = _decode_json_object_bytes(payload=candidate)
            if decoded is not None:
                return decoded
    if data_lines:
        trailing = _decode_json_object_bytes(payload="\n".join(data_lines).encode("utf-8"))
        return trailing
    return None


def _decode_mcp_jsonrpc_body(*, content_type: str, body: bytes) -> JsonObject | None:
    """Decode one MCP JSON-RPC response object from JSON or SSE content types.

    Args:
        content_type: Lowercased HTTP ``Content-Type`` header value.
        body: Bounded response body bytes.
    Return:
        Decoded JSON-RPC object mapping or None when unparseable.
    """
    if "text/event-stream" in content_type:
        result = _extract_sse_json_payload(text=body.decode("utf-8", errors="replace"))
        return result
    result = _decode_json_object_bytes(payload=body)
    return result


def _extract_tool_names_from_result(
    *,
    rpc_obj: JsonObject | None,
) -> tuple[tuple[str, ...], int] | None:
    """Extract ordered distinct tool names from a JSON-RPC ``tools/list`` response.

    Args:
        rpc_obj: Decoded JSON-RPC response object.
    Return:
        Tuple ``(available_tools, tools_count)`` when ``result.tools`` is a list, else None.
    """
    result_obj = as_json_object(value=rpc_obj.get("result")) if rpc_obj is not None else None
    tools_arr = as_json_array(value=result_obj.get("tools")) if result_obj is not None else None
    if tools_arr is None:
        return None
    seen: set[str] = set()
    names: list[str] = []
    for entry in tools_arr[:_HTTPS_PROBE_MAX_TOOLS]:
        entry_obj = as_json_object(value=entry)
        tool_name = (
            bounded_optional_str(value=entry_obj.get("name"), limit=_HTTPS_PROBE_TOOL_NAME_LIMIT)
            if entry_obj is not None
            else None
        )
        if tool_name is not None and tool_name not in seen:
            seen.add(tool_name)
            names.append(tool_name)
    outcome = (tuple(names), len(names))
    return outcome


def _classify_non_2xx_probe(*, status_code: int) -> HttpsMcpProbeResult:
    """Classify a non-2xx HTTPS MCP probe response into a structured result.

    Args:
        status_code: HTTP response status code returned by the remote MCP server.
    Return:
        Structured HttpsMcpProbeResult distinguishing OAuth-required 401/403 from errors.
    """
    if status_code in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}:
        healthy = True
        detail = _AUTH_REQUIRED_DETAIL
    elif status.HTTP_500_INTERNAL_SERVER_ERROR <= status_code <= 599:
        healthy = False
        detail = f"원격 MCP 서버 연결 불가 (HTTP {status_code})"
    else:
        healthy = False
        detail = f"원격 MCP 엔드포인트 오류 (HTTP {status_code})"
    result = HttpsMcpProbeResult(
        healthy=healthy,
        initialized=False,
        status_code=status_code,
        detail=detail,
        tools_count=None,
        available_tools=(),
        tool_names=(),
    )
    return result


async def _probe_tools_list(
    *,
    client: httpx.AsyncClient,
    url: str,
    session_id: str | None,
) -> tuple[tuple[str, ...], int] | None:
    """Attempt one non-mutating JSON-RPC ``tools/list`` call after an unauthenticated 200 init.

    Args:
        client: Active bounded httpx.AsyncClient for this probe.
        url: Normalized remote HTTPS MCP endpoint URL.
        session_id: Optional ``Mcp-Session-Id`` echoed by the ``initialize`` response.
    Return:
        Tuple ``(available_tools, tools_count)`` when discovered, else None.
    """
    headers = dict(_BASE_PROBE_HEADERS)
    if session_id is not None:
        headers["Mcp-Session-Id"] = session_id
    try:
        async with client.stream(
            "POST", url, json=_TOOLS_LIST_REQUEST_BODY, headers=headers
        ) as resp:
            status_code = resp.status_code
            content_type = resp.headers.get("content-type", "").lower()
            is_2xx = status.HTTP_200_OK <= status_code < status.HTTP_300_MULTIPLE_CHOICES
            body = await _read_bounded_probe_body(response=resp) if is_2xx else b""
    except httpx.HTTPError:
        return None
    if not is_2xx:
        return None
    rpc_obj = _decode_mcp_jsonrpc_body(content_type=content_type, body=body)
    result = _extract_tool_names_from_result(rpc_obj=rpc_obj)
    return result


async def _execute_https_mcp_probe(
    *,
    url: str,
    transport: httpx.AsyncBaseTransport | None,
) -> HttpsMcpProbeResult:
    """Execute one uncached MCP JSON-RPC ``initialize`` (and optional ``tools/list``) probe.

    Args:
        url: Normalized remote HTTPS MCP endpoint URL.
        transport: Optional httpx transport override for deterministic testing.
    Return:
        Structured HttpsMcpProbeResult without raising on network or HTTP failures.
    """
    try:
        async with _build_https_probe_client(transport=transport) as client:
            async with client.stream(
                "POST", url, json=_INITIALIZE_REQUEST_BODY, headers=_BASE_PROBE_HEADERS
            ) as resp:
                status_code = resp.status_code
                content_type = resp.headers.get("content-type", "").lower()
                session_id = optional_non_empty_str(value=resp.headers.get("mcp-session-id"))
                is_2xx = status.HTTP_200_OK <= status_code < status.HTTP_300_MULTIPLE_CHOICES
                body = await _read_bounded_probe_body(response=resp) if is_2xx else b""
            if not is_2xx:
                non_2xx = _classify_non_2xx_probe(status_code=status_code)
                return non_2xx
            rpc_obj = _decode_mcp_jsonrpc_body(content_type=content_type, body=body)
            initialized = rpc_obj is not None and isinstance(rpc_obj.get("result"), dict)
            available_tools: tuple[str, ...] = ()
            tools_count: int | None = None
            if initialized:
                discovered = await _probe_tools_list(client=client, url=url, session_id=session_id)
                if discovered is not None:
                    available_tools, tools_count = discovered
            result = HttpsMcpProbeResult(
                healthy=True,
                initialized=initialized,
                status_code=status_code,
                detail=None,
                tools_count=tools_count,
                available_tools=available_tools,
                tool_names=tuple(sorted(available_tools)[:_HTTPS_PROBE_MAX_TOOL_NAMES]),
            )
            return result
    except httpx.HTTPError:
        failed = HttpsMcpProbeResult(
            healthy=False,
            initialized=False,
            status_code=None,
            detail=_NETWORK_ERROR_DETAIL,
            tools_count=None,
            available_tools=(),
            tool_names=(),
        )
        return failed


async def _probe_and_cache(
    *,
    normalized_url: str,
    transport: httpx.AsyncBaseTransport | None,
    use_cache: bool,
) -> HttpsMcpProbeResult:
    """Resolve one HTTPS MCP probe through the optional 15-second TTL cache.

    Args:
        normalized_url: Validated ``https://`` URL key.
        transport: Optional httpx transport override for deterministic tests.
        use_cache: When True, reuse and populate the TTL cache.
    Return:
        Structured HttpsMcpProbeResult.
    """
    cached = (
        _read_cached_probe(normalized_url=normalized_url, now_monotonic=time.monotonic())
        if use_cache
        else None
    )
    if cached is not None:
        return cached
    result = await _execute_https_mcp_probe(url=normalized_url, transport=transport)
    if use_cache:
        _store_cached_probe(
            normalized_url=normalized_url, probe=result, now_monotonic=time.monotonic()
        )
    return result


async def probe_https_mcp_server(
    *,
    url: str,
    transport: httpx.AsyncBaseTransport | None = None,
    use_cache: bool = True,
) -> HttpsMcpProbeResult:
    """Probe a remote HTTPS Streamable HTTP MCP URL using a bounded 15s TTL cache.

    Args:
        url: Registered Streamable HTTP ``https://`` endpoint URL.
        transport: Optional httpx transport override used by tests.
        use_cache: When True, reuse and populate the 15-second module-level TTL cache.
    Return:
        Structured HttpsMcpProbeResult capturing reachability, auth requirement, or error detail.
    """
    normalized_url = url.strip()
    if not normalized_url.startswith("https://"):
        invalid = HttpsMcpProbeResult(
            healthy=False,
            initialized=False,
            status_code=None,
            detail="원격 MCP 엔드포인트 오류 (HTTPS URL 필요)",
            tools_count=None,
            available_tools=(),
            tool_names=(),
        )
        return invalid
    result = await _probe_and_cache(
        normalized_url=normalized_url, transport=transport, use_cache=use_cache
    )
    return result


def map_https_probe_to_diagnostic_status(
    *,
    probe: HttpsMcpProbeResult,
) -> tuple[McpDiagnosticProbeStatusEnum, int | None]:
    """Map one HttpsMcpProbeResult to closed MCP Registry diagnostic status and tool count.

    Args:
        probe: Completed remote HTTPS MCP reachability probe result.
    Return:
        Tuple ``(probe_status, tools_count)`` preserving the READY-only count invariant.
    """
    if probe.healthy and probe.initialized and probe.tools_count is not None:
        result: tuple[McpDiagnosticProbeStatusEnum, int | None] = (
            McpDiagnosticProbeStatusEnum.READY,
            probe.tools_count,
        )
    elif probe.healthy and probe.status_code in {
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
    }:
        result = (McpDiagnosticProbeStatusEnum.AUTH_PENDING, None)
    elif probe.healthy:
        result = (McpDiagnosticProbeStatusEnum.UNVERIFIED, None)
    else:
        result = (McpDiagnosticProbeStatusEnum.UNAVAILABLE, None)
    return result
