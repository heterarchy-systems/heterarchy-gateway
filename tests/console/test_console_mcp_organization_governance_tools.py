"""Read-only native Organization governance and succession MCP tools."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_governance_test_builder import (
    MOTION_ID,
    ORGANIZATION_ID,
    SELECTION_ID,
    TEAM_ID,
    governance_wire,
    motion_wire,
    selection_wire,
)

_GOVERNANCE = f"/internal/v1/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/governance"
_MISSING_MOTION_ID = "00000000-0000-7000-8000-000000000495"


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


def test_mcp_governance_tools_return_orchestration_json_and_surface_rejections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Governance MCP tools render the strict Orchestration reply; a rejection becomes isError."""
    governance_reply = governance_wire(standing="RECALL_REVIEW")
    motion_reply: dict[str, JsonValue] = {"motion": motion_wire(closed=True)}
    selection_reply: dict[str, JsonValue] = {"selection": selection_wire()}
    routes: RouteResponseTable = {
        ("GET", _GOVERNANCE): (200, governance_reply),
        ("GET", f"{_GOVERNANCE}/motions/{MOTION_ID}"): (200, motion_reply),
        ("GET", f"{_GOVERNANCE}/successor-selections/{SELECTION_ID}"): (200, selection_reply),
        ("GET", f"{_GOVERNANCE}/motions/{_MISSING_MOTION_ID}"): (
            404,
            {"code": "MOTION_NOT_FOUND", "message": "no such motion", "retryable": False},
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
        governance = _call(client, "heterarchy_get_team_governance", scope)
        found = _call(client, "heterarchy_get_team_motion", {**scope, "motion_id": MOTION_ID})
        missing = _call(
            client, "heterarchy_get_team_motion", {**scope, "motion_id": _MISSING_MOTION_ID}
        )
        malformed = _call(client, "heterarchy_get_team_motion", {**scope, "motion_id": "m-1"})
        selection = _call(
            client,
            "heterarchy_get_team_successor_selection",
            {**scope, "selection_id": SELECTION_ID},
        )

    assert governance == (False, json.dumps(governance_reply, indent=2))
    assert found == (False, json.dumps(motion_reply, indent=2))
    assert selection == (False, json.dumps(selection_reply, indent=2))
    assert missing[0] is True
    assert "404 MOTION_NOT_FOUND" in missing[1]
    assert malformed[0] is True
    assert seen_paths == [
        _GOVERNANCE,
        f"{_GOVERNANCE}/motions/{MOTION_ID}",
        f"{_GOVERNANCE}/motions/{_MISSING_MOTION_ID}",
        f"{_GOVERNANCE}/successor-selections/{SELECTION_ID}",
    ]
