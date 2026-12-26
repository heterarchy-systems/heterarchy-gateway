"""Boundary tests for remote HTTPS MCP reachability probe and receipt enrichment."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status

import app.console.application.mcp_registry.console_mcp_https_probe as https_probe_mod
from app.console.application.mcp_registry.console_mcp_https_probe import (
    clear_https_mcp_probe_cache,
    probe_https_mcp_server,
)
from app.console.application.mcp_registry.console_mcp_receipt_enrichment import (
    enrich_mounted_mcp_receipt_items,
    enrich_run_mcp_execution_receipt,
)
from app.console.utils.runner_proxy_utils import (
    parse_mounted_mcp_receipt_items,
    parse_run_mcp_execution_receipt,
)
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


@pytest.mark.asyncio
async def test_https_mcp_probe_classifies_statuses_and_uses_ttl_cache() -> None:
    """Classify 200 JSON-RPC/SSE, 401/403 OAuth, 502, 404, and timeout cleanly with TTL caching."""
    clear_https_mcp_probe_cache()
    calls: list[tuple[str, str | None]] = []

    def ok_json_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = str(body.get("method"))
        calls.append((method, request.headers.get("mcp-session-id")))
        if method == "initialize":
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"mcp-session-id": "sess-123"},
                json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
            )
        return httpx.Response(
            status.HTTP_200_OK,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "tools": [
                        {"name": "live_status"},
                        {"name": "portfolio_overview"},
                        {"name": "live_status"},
                    ]
                },
            },
        )

    ok_result = await probe_https_mcp_server(
        url="https://healthy.mcp.test/mcp",
        transport=httpx.MockTransport(ok_json_handler),
    )
    assert ok_result.healthy is True
    assert ok_result.initialized is True
    assert ok_result.status_code == status.HTTP_200_OK
    assert ok_result.detail is None
    assert ok_result.tools_count == 2
    assert ok_result.available_tools == ("live_status", "portfolio_overview")
    assert calls == [("initialize", None), ("tools/list", "sess-123")]

    cached_result = await probe_https_mcp_server(
        url="https://healthy.mcp.test/mcp",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(status.HTTP_502_BAD_GATEWAY, text="should not run")
        ),
    )
    assert cached_result == ok_result
    assert len(calls) == 2

    def sse_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("method") == "initialize":
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                content=b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"serverInfo":{}}}\n\n',
            )
        return httpx.Response(
            status.HTTP_200_OK,
            headers={"content-type": "text/event-stream"},
            content=b'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"sse_tool"}]}}\n\n',
        )

    sse_result = await probe_https_mcp_server(
        url="https://sse.mcp.test/mcp",
        transport=httpx.MockTransport(sse_handler),
    )
    assert sse_result.healthy is True
    assert sse_result.initialized is True
    assert sse_result.tools_count == 1
    assert sse_result.available_tools == ("sse_tool",)

    auth_result = await probe_https_mcp_server(
        url="https://oauth.mcp.test/mcp",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(status.HTTP_401_UNAUTHORIZED, text="unauthorized")
        ),
    )
    assert auth_result.healthy is True
    assert auth_result.initialized is False
    assert auth_result.status_code == status.HTTP_401_UNAUTHORIZED
    assert auth_result.detail == "원격 MCP 서버 응답 확인 (HTTP 401/403 · CLI OAuth 인증 필요)"
    assert auth_result.tools_count is None
    assert auth_result.available_tools == ()

    bad_gateway = await probe_https_mcp_server(
        url="https://down.mcp.test/mcp",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(status.HTTP_502_BAD_GATEWAY, text="Bad Gateway")
        ),
    )
    assert bad_gateway.healthy is False
    assert bad_gateway.initialized is False
    assert bad_gateway.status_code == status.HTTP_502_BAD_GATEWAY
    assert bad_gateway.detail == "원격 MCP 서버 연결 불가 (HTTP 502)"

    not_found = await probe_https_mcp_server(
        url="https://missing.mcp.test/mcp",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(status.HTTP_404_NOT_FOUND, text="Not Found")
        ),
    )
    assert not_found.healthy is False
    assert not_found.status_code == status.HTTP_404_NOT_FOUND
    assert not_found.detail == "원격 MCP 엔드포인트 오류 (HTTP 404)"

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timed_out = await probe_https_mcp_server(
        url="https://slow.mcp.test/mcp",
        transport=httpx.MockTransport(timeout_handler),
    )
    assert timed_out.healthy is False
    assert timed_out.initialized is False
    assert timed_out.status_code is None
    assert timed_out.detail == "원격 MCP 서버 연결 시간 초과 또는 네트워크 오류"
    clear_https_mcp_probe_cache()


def test_mcp_registry_https_probe_upgrades_runner_unverified_using_mock_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replace Runner's generic unverified HTTPS status with live reachability classification."""
    clear_https_mcp_probe_cache()
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    runner_mode = "unverified"
    https_mode = "ok_200"
    https_probe_calls: list[str] = []

    def runner_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == (
            "/v1/mcp/servers/sky-backcraft/diagnostic-probe"
        ):
            if runner_mode == "stale_409":
                return httpx.Response(status.HTTP_409_CONFLICT, json={"code": "STALE"})
            return httpx.Response(
                status.HTTP_200_OK,
                json={"serverId": "sky-backcraft", "status": "unverified", "toolsCount": None},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    def https_handler(request: httpx.Request) -> httpx.Response:
        https_probe_calls.append(str(request.url))
        if https_mode == "ok_200":
            body = json.loads(request.content.decode("utf-8"))
            if body.get("method") == "initialize":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {"tools": [{"name": "live_status"}, {"name": "realtime_status"}]},
                },
            )
        if https_mode == "auth_401":
            return httpx.Response(status.HTTP_401_UNAUTHORIZED, text="oauth required")
        if https_mode == "err_502":
            return httpx.Response(status.HTTP_502_BAD_GATEWAY, text="bad gateway")
        raise httpx.ConnectTimeout("timeout", request=request)

    def build_mock_probe_client(*, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
        active_transport = (
            transport if transport is not None else httpx.MockTransport(https_handler)
        )
        return httpx.AsyncClient(timeout=2.5, follow_redirects=False, transport=active_transport)

    monkeypatch.setattr(https_probe_mod, "_build_https_probe_client", build_mock_probe_client)

    with GatewayTestClientBuilder().with_handler(runner_handler).build_client() as client:
        registered = client.put(
            "/diagnostics/console/mcp-registry/sky-backcraft",
            json={
                "serverId": "sky-backcraft",
                "displayName": "Sky Backcraft",
                "transport": "streamable_http",
                "url": "https://skybackcraft.store/mcp",
                "accessClass": "write_capable",
                "scope": "global",
                "workspaceIds": [],
                "enabled": True,
            },
        )
        assert registered.status_code == status.HTTP_200_OK, registered.text

        cases: list[tuple[str, str, str, int | None]] = [
            ("unverified", "ok_200", "ready", 2),
            ("unverified", "auth_401", "auth_pending", None),
            ("unverified", "err_502", "unavailable", None),
            ("unverified", "timeout", "unavailable", None),
            ("stale_409", "ok_200", "not_synced", None),
        ]
        for next_runner_mode, next_https_mode, expected_status, expected_tools in cases:
            clear_https_mcp_probe_cache()
            runner_mode = next_runner_mode
            https_mode = next_https_mode
            before_calls = len(https_probe_calls)
            res = client.post("/diagnostics/console/mcp-registry/sky-backcraft/probe", json={})
            assert res.status_code == status.HTTP_200_OK, res.text
            assert res.json() == {
                "serverId": "sky-backcraft",
                "status": expected_status,
                "toolsCount": expected_tools,
            }
            if next_runner_mode == "stale_409":
                assert len(https_probe_calls) == before_calls
    clear_https_mcp_probe_cache()


@pytest.mark.asyncio
async def test_receipt_legacy_decode_and_https_502_enrichment_with_available_tools() -> None:
    """Decode legacy receipts lacking available_tools and enrich unbridged HTTPS receipts."""
    clear_https_mcp_probe_cache()
    legacy_payload: JsonObject = {
        "servers": [
            {
                "server_id": "sky-backcraft",
                "transport": "streamable_http",
                "access_class": "write_capable",
                "read_only_tools": False,
                "bridged": False,
                "warm_running": False,
                "initialized": False,
                "tools_count": None,
                "last_error": None,
                "tool_calls_ok": 0,
                "tool_calls_failed": 0,
                "tools_called": [],
            },
            {
                "server_id": "alexandria",
                "transport": "stdio",
                "access_class": "read_only",
                "read_only_tools": True,
                "bridged": True,
                "warm_running": True,
                "initialized": True,
                "tools_count": 3,
                "available_tools": ["alexandria_recall", "alexandria_read_note"],
                "last_error": None,
                "tool_calls_ok": 1,
                "tool_calls_failed": 0,
                "tools_called": ["alexandria_recall"],
            },
        ]
    }
    parsed_receipt = parse_run_mcp_execution_receipt(raw=legacy_payload)
    assert parsed_receipt is not None
    assert parsed_receipt.servers[0].available_tools == []
    assert parsed_receipt.servers[1].available_tools == [
        "alexandria_recall",
        "alexandria_read_note",
    ]

    mounted_raw: JsonValue = [
        {
            "server_id": "sky-backcraft",
            "transport": "streamable_http",
            "access_class": "write_capable",
            "read_only_tools": False,
            "bridged": False,
            "warm_running": False,
            "initialized": False,
            "tools_count": None,
            "last_error": None,
        }
    ]
    mounted_items = parse_mounted_mcp_receipt_items(raw=mounted_raw)
    assert mounted_items[0].available_tools == []

    urls = {"sky-backcraft": "https://skybackcraft.store/mcp"}
    transport_502 = httpx.MockTransport(
        lambda _req: httpx.Response(status.HTTP_502_BAD_GATEWAY, text="Bad Gateway")
    )
    enriched_mounted = await enrich_mounted_mcp_receipt_items(
        items=mounted_items,
        https_urls_by_server_id=urls,
        transport=transport_502,
    )
    assert enriched_mounted[0].last_error == "원격 MCP 서버 연결 불가 (HTTP 502)"
    assert enriched_mounted[0].available_tools == []

    enriched_receipt = await enrich_run_mcp_execution_receipt(
        receipt=parsed_receipt,
        https_urls_by_server_id=urls,
        transport=transport_502,
    )
    assert enriched_receipt is not None
    assert enriched_receipt.servers[0].last_error == "원격 MCP 서버 연결 불가 (HTTP 502)"
    assert enriched_receipt.servers[1].last_error is None
    assert enriched_receipt.servers[1].available_tools == [
        "alexandria_recall",
        "alexandria_read_note",
    ]

    clear_https_mcp_probe_cache()

    def healthy_200_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("method") == "initialize":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
            )
        return httpx.Response(
            status.HTTP_200_OK,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"tools": [{"name": "live_status"}, {"name": "portfolio_overview"}]},
            },
        )

    healthy_receipt = await enrich_run_mcp_execution_receipt(
        receipt=parsed_receipt,
        https_urls_by_server_id=urls,
        transport=httpx.MockTransport(healthy_200_handler),
    )
    assert healthy_receipt is not None
    assert healthy_receipt.servers[0].initialized is True
    assert healthy_receipt.servers[0].tools_count == 2
    assert healthy_receipt.servers[0].available_tools == ["live_status", "portfolio_overview"]
    assert healthy_receipt.servers[0].last_error is None
    clear_https_mcp_probe_cache()


def test_chat_stream_enriches_started_and_final_mcp_receipt_on_https_502(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Propagate HTTPS 502 last_error and available_tools across 1:1 chat SSE started & final."""
    clear_https_mcp_probe_cache()
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    def runner_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            body = json.loads(request.content.decode("utf-8"))
            run_id_str = str(body["run_id"])
            started_json = json.dumps(
                {
                    "run_id": run_id_str,
                    "provider": "claude",
                    "model_id": "claude-fable-5-2",
                    "effect": "high",
                    "workspace_bound": False,
                    "web_search_enabled": False,
                    "mounted_mcp_servers": [
                        {
                            "server_id": "sky-backcraft",
                            "transport": "streamable_http",
                            "access_class": "write_capable",
                            "read_only_tools": False,
                            "bridged": False,
                            "warm_running": False,
                            "initialized": False,
                            "tools_count": None,
                            "available_tools": [],
                            "last_error": None,
                        }
                    ],
                }
            )
            final_json = json.dumps(
                {
                    "run_id": run_id_str,
                    "execution_status": "completed",
                    "reply": "원격 MCP 상태를 확인했습니다.",
                    "latency_ms": 120,
                    "events": [],
                    "mcp_receipt": {
                        "servers": [
                            {
                                "server_id": "sky-backcraft",
                                "transport": "streamable_http",
                                "access_class": "write_capable",
                                "read_only_tools": False,
                                "bridged": False,
                                "warm_running": False,
                                "initialized": False,
                                "tools_count": None,
                                "available_tools": [],
                                "last_error": None,
                                "tool_calls_ok": 0,
                                "tool_calls_failed": 0,
                                "tools_called": [],
                            }
                        ]
                    },
                }
            )
            sse_body = (
                f"event: started\ndata: {started_json}\n\nevent: final\ndata: {final_json}\n\n"
            )
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                content=sse_body.encode("utf-8"),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    def build_502_probe_client(*, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
        active_transport = (
            transport
            if transport is not None
            else httpx.MockTransport(
                lambda _req: httpx.Response(status.HTTP_502_BAD_GATEWAY, text="Bad Gateway")
            )
        )
        return httpx.AsyncClient(timeout=2.5, follow_redirects=False, transport=active_transport)

    monkeypatch.setattr(https_probe_mod, "_build_https_probe_client", build_502_probe_client)

    with GatewayTestClientBuilder().with_handler(runner_handler).build_client() as client:
        reg = client.put(
            "/diagnostics/console/mcp-registry/sky-backcraft",
            json={
                "serverId": "sky-backcraft",
                "displayName": "Sky Backcraft",
                "transport": "streamable_http",
                "url": "https://skybackcraft.store/mcp",
                "accessClass": "write_capable",
                "scope": "global",
                "workspaceIds": [],
                "enabled": True,
            },
        )
        assert reg.status_code == status.HTTP_200_OK, reg.text

        stream_resp = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "mcp-https-502-thread",
                "message": "sky-backcraft 상태 점검",
                "provider": "claude",
                "model_id": "claude-fable-5-2",
                "effect": "high",
            },
        )
        assert stream_resp.status_code == status.HTTP_200_OK, stream_resp.text
        frames: dict[str, JsonObject] = {}
        current_event: str | None = None
        for line in stream_resp.text.splitlines():
            if line.startswith("event: "):
                current_event = line[7:].strip()
            elif line.startswith("data: ") and current_event is not None:
                parsed = json.loads(line[6:])
                assert isinstance(parsed, dict)
                frames[current_event] = parsed

        started_servers = frames["started"]["mounted_mcp_servers"]
        assert isinstance(started_servers, list)
        first_started = started_servers[0]
        assert isinstance(first_started, dict)
        assert first_started["last_error"] == "원격 MCP 서버 연결 불가 (HTTP 502)"
        assert first_started["available_tools"] == []

        final_receipt = frames["final"]["mcp_receipt"]
        assert isinstance(final_receipt, dict)
        final_servers = final_receipt["servers"]
        assert isinstance(final_servers, list)
        first_final = final_servers[0]
        assert isinstance(first_final, dict)
        assert first_final["last_error"] == "원격 MCP 서버 연결 불가 (HTTP 502)"
        assert first_final["available_tools"] == []
    clear_https_mcp_probe_cache()
