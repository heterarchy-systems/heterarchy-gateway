"""Read-only native Organization Mission MCP tools (frozen organization slice-2)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_mission_test_builder import (
    MISSION_ID,
    ORGANIZATION_ID,
    TEAM_ID,
    mission_list_wire,
    mission_wire,
)

_MISSIONS = f"/internal/v1/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/missions"
_MISSING_MISSION_ID = "00000000-0000-7000-8000-000000000396"


def _call(client: TestClient, name: str, arguments: dict[str, JsonValue]) -> tuple[bool, str]:
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": name,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    ).json()
    result_body = reply["result"]
    text = result_body["content"][0]["text"]
    is_error = result_body["isError"]
    assert isinstance(text, str) and isinstance(is_error, bool)
    result = is_error, text
    return result


def test_mcp_mission_tools_return_orchestration_json_and_surface_rejections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mission MCP tools render the strict Orchestration reply; a rejection becomes isError."""
    list_reply = mission_list_wire()
    read_reply: dict[str, JsonValue] = {"mission": mission_wire()}
    routes: RouteResponseTable = {
        ("GET", _MISSIONS): (200, list_reply),
        ("GET", f"{_MISSIONS}/{MISSION_ID}"): (200, read_reply),
        ("GET", f"{_MISSIONS}/{_MISSING_MISSION_ID}"): (
            404,
            {"code": "MISSION_NOT_FOUND", "message": "no such mission", "retryable": False},
        ),
    }
    seen_paths: list[str] = []

    def record_request(request: httpx.Request) -> None:
        seen_paths.append(request.url.path)

    scope: dict[str, JsonValue] = {"organization_id": ORGANIZATION_ID, "team_id": TEAM_ID}
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_route_table(routes, on_match=record_request)
        .build_client() as client
    ):
        listed = _call(client, "heterarchy_list_team_missions", scope)
        found = _call(client, "heterarchy_get_team_mission", {**scope, "mission_id": MISSION_ID})
        missing = _call(
            client, "heterarchy_get_team_mission", {**scope, "mission_id": _MISSING_MISSION_ID}
        )
        malformed = _call(client, "heterarchy_get_team_mission", {**scope, "mission_id": "m-1"})

    assert listed == (False, json.dumps(list_reply, indent=2))
    assert found == (False, json.dumps(read_reply, indent=2))
    assert missing[0] is True
    assert "404 MISSION_NOT_FOUND" in missing[1]
    assert malformed[0] is True
    assert seen_paths == [
        _MISSIONS,
        f"{_MISSIONS}/{MISSION_ID}",
        f"{_MISSIONS}/{_MISSING_MISSION_ID}",
    ]
