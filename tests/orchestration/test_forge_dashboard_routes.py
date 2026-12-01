"""Read-only contract tests for Forge dashboard Gateway pass-throughs."""

from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_WORKSPACE_ID = "00000000-0000-7000-8000-000000000101"
_LOCATION_ID = "00000000-0000-7000-8000-000000000102"
_ACTIVITY_ID = "00000000-0000-7000-8000-000000000103"
_GOAL_ID = "00000000-0000-7000-8000-000000000104"
_NODE_ID = "00000000-0000-7000-8000-000000000105"
_GOAL_LIST_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/forge/goal-list"
_DAG_PROGRESS_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/forge/dag-progress"
_GOAL_LIST_SOURCE_PATH = f"/internal/v1/workspaces/{_WORKSPACE_ID}/forge/goal-list"
_DAG_PROGRESS_SOURCE_PATH = f"/internal/v1/workspaces/{_WORKSPACE_ID}/forge/dag-progress"
_SCOPE: JsonValue = {
    "workspaceId": _WORKSPACE_ID,
    "locationId": _LOCATION_ID,
    "locationRevision": 1,
    "workspaceRevision": 2,
    "locator": "v1:location:2:workspace",
}
_GOAL_LIST_REQUEST: JsonValue = {
    "scope": _SCOPE,
    "sessionId": None,
    "activityId": _ACTIVITY_ID,
    "limit": 100,
}
_DAG_PROGRESS_REQUEST: JsonValue = {
    "scope": _SCOPE,
    "sessionId": None,
    "activityId": _ACTIVITY_ID,
    "goalId": _GOAL_ID,
}


def _goal_wire(*, workspace_id: str = _WORKSPACE_ID) -> JsonValue:
    result: JsonValue = {
        "goalId": _GOAL_ID,
        "workspaceId": workspace_id,
        "revision": 3,
        "status": {"kind": "active", "reason": None},
        "objective": "Complete the backend contract",
        "successCriteria": ["DAG is identity-bound"],
        "constraints": [],
        "outOfScope": [],
        "verificationRequirements": [
            {"kind": "execution_succeeded", "description": "Run focused checks"}
        ],
        "stopConditions": [],
        "createdAtMs": 100,
        "updatedAtMs": 200,
    }
    return result


def _dag_progress_wire(
    *,
    workspace_id: str = _WORKSPACE_ID,
    activity_id: str = _ACTIVITY_ID,
    goal_id: str = _GOAL_ID,
    counts: JsonValue | None = None,
) -> JsonValue:
    result: JsonValue = {
        "workspaceId": workspace_id,
        "activityId": activity_id,
        "goalId": goal_id,
        "goalRevision": 3,
        "dagRevision": 4,
        "revisionId": "dag-revision-4",
        "sourceState": "current",
        "nodes": [
            {
                "nodeId": _NODE_ID,
                "title": "Run validation",
                "nodeRevision": 2,
                "status": "stopped",
            }
        ],
        "counts": counts
        if counts is not None
        else {
            "pending": 0,
            "running": 0,
            "stopped": 1,
            "verified": 0,
            "failed": 0,
            "unknown": 0,
        },
        "canonical": {"status": "pending"},
        "additiveSourceField": "ignored by the stable public projection",
    }
    return result


def _client(
    routes: RouteResponseTable,
    *,
    on_match: Callable[[httpx.Request], None] | None = None,
) -> TestClient:
    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": "Bearer dashboard-caller"})
    return client


def _request_body(request: httpx.Request) -> dict[str, JsonValue]:
    payload = decode_json(request.content)
    if not isinstance(payload, dict):
        raise AssertionError("Expected upstream request JSON object")
    return payload


def test_goal_list_and_dag_progress_forward_exact_selectors_and_keep_settlement_separate() -> None:
    captured: list[httpx.Request] = []
    routes: RouteResponseTable = {
        ("POST", _GOAL_LIST_SOURCE_PATH): (200, {"goals": [_goal_wire()]}),
        ("POST", _DAG_PROGRESS_SOURCE_PATH): (200, _dag_progress_wire()),
    }
    client = _client(routes, on_match=captured.append)

    with client:
        goal_response = client.post(_GOAL_LIST_PATH, json=_GOAL_LIST_REQUEST)
        progress_response = client.post(_DAG_PROGRESS_PATH, json=_DAG_PROGRESS_REQUEST)

    assert goal_response.status_code == 200, goal_response.json()
    assert goal_response.json()["goals"][0]["goalId"] == _GOAL_ID
    assert progress_response.status_code == 200
    assert progress_response.json()["nodes"][0]["status"] == "stopped"
    assert progress_response.json()["canonical"] == {"status": "pending"}
    assert "additiveSourceField" not in progress_response.json()
    assert [request.url.path for request in captured] == [
        _GOAL_LIST_SOURCE_PATH,
        _DAG_PROGRESS_SOURCE_PATH,
    ]
    assert _request_body(captured[0]) == _GOAL_LIST_REQUEST
    assert _request_body(captured[1]) == _DAG_PROGRESS_REQUEST


def test_dag_progress_rejects_source_identity_mismatch_and_inconsistent_counts() -> None:
    mismatched_identity = _client(
        {("POST", _DAG_PROGRESS_SOURCE_PATH): (200, _dag_progress_wire(goal_id=_ACTIVITY_ID))}
    )
    with mismatched_identity:
        identity_response = mismatched_identity.post(_DAG_PROGRESS_PATH, json=_DAG_PROGRESS_REQUEST)

    assert identity_response.status_code == 502
    assert identity_response.json()["code"] == "orchestration_invalid_payload"

    mismatched_counts = _client(
        {
            ("POST", _DAG_PROGRESS_SOURCE_PATH): (
                200,
                _dag_progress_wire(
                    counts={
                        "pending": 1,
                        "running": 0,
                        "stopped": 0,
                        "verified": 0,
                        "failed": 0,
                        "unknown": 0,
                    }
                ),
            )
        }
    )
    with mismatched_counts:
        counts_response = mismatched_counts.post(_DAG_PROGRESS_PATH, json=_DAG_PROGRESS_REQUEST)

    assert counts_response.status_code == 502
    assert counts_response.json()["code"] == "orchestration_invalid_payload"


def test_dashboard_selectors_require_explicit_session_and_goal_fields() -> None:
    client = _client({})
    with client:
        missing_session = client.post(
            _GOAL_LIST_PATH,
            json={
                "scope": _SCOPE,
                "activityId": _ACTIVITY_ID,
                "limit": 100,
            },
        )
        missing_goal = client.post(
            _DAG_PROGRESS_PATH,
            json={"scope": _SCOPE, "sessionId": None, "activityId": _ACTIVITY_ID},
        )

    assert missing_session.status_code == 422
    assert missing_goal.status_code == 422


def test_dashboard_scope_must_match_workspace_route_before_upstream_call() -> None:
    captured: list[httpx.Request] = []
    client = _client({}, on_match=captured.append)
    mismatched_scope: JsonValue = {
        "workspaceId": _LOCATION_ID,
        "locationId": _LOCATION_ID,
        "locationRevision": 1,
        "workspaceRevision": 2,
        "locator": "v1:location:2:workspace",
    }

    with client:
        response = client.post(
            _DAG_PROGRESS_PATH,
            json={
                "scope": mismatched_scope,
                "sessionId": None,
                "activityId": _ACTIVITY_ID,
                "goalId": _GOAL_ID,
            },
        )

    assert response.status_code == 400
    assert response.json()["code"] == "orchestration_invalid_request"
    assert captured == []
