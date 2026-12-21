"""Contract tests for Orchestration Organization BFF routes and mock governance removal."""

from collections.abc import Callable

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_WORKSPACE_ID = "00000000-0000-7000-8000-000000000001"
_OTHER_WORKSPACE_ID = "00000000-0000-7000-8000-000000000099"
_LOCATION_ID = "00000000-0000-7000-8000-000000000002"
_TEAM_ID = "00000000-0000-7000-8000-000000000003"
_OTHER_TEAM_ID = "00000000-0000-7000-8000-000000000098"
_ACTIVITY_ID = "00000000-0000-7000-8000-000000000004"
_REQUEST_ID = "00000000-0000-7000-8000-000000000005"
_PARTICIPATION_ID = "00000000-0000-7000-8000-000000000006"
_PROFILE_ID = "00000000-0000-7000-8000-000000000007"
_PARTICIPANT_ID = "00000000-0000-7000-8000-000000000008"
_SESSION_ID = "00000000-0000-7000-8000-000000000009"
_ELECTION_ID = "00000000-0000-7000-8000-000000000010"
_REVIEW_CURSOR_ID = "00000000-0000-7000-8000-000000000011"


def _build_client(
    routes: RouteResponseTable,
    *,
    on_match: Callable[[httpx.Request], None] | None = None,
) -> TestClient:
    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": "Bearer operator-token"})
    result = client
    return result


def _workspace_scope(*, workspace_id: str = _WORKSPACE_ID) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "workspaceId": workspace_id,
        "locationId": _LOCATION_ID,
        "locationRevision": 1,
        "workspaceRevision": 4,
        "locator": "v1:loc:1:ws:4",
    }
    return result


def test_teams_and_members_passthrough_forwards_headers_and_query_params() -> None:
    captured: list[tuple[str, str, str | None, str | None]] = []

    def on_match(request: httpx.Request) -> None:
        captured.append(
            (
                request.url.path,
                str(request.url.query.decode("ascii")),
                request.headers.get("authorization"),
                request.headers.get("x-orchestration-session-id"),
            )
        )

    teams_body: dict[str, JsonValue] = {
        "items": [
            {
                "teamId": _TEAM_ID,
                "workspaceId": _WORKSPACE_ID,
                "name": "Alpha",
                "purpose": "Consensus lane",
                "state": "active",
                "revision": 1,
                "createdAtMs": 1_700_000_000_000,
                "updatedAtMs": 1_700_000_001_000,
                "formedAtMs": 1_700_000_000_500,
            }
        ],
        "truncated": False,
    }
    members_body: dict[str, JsonValue] = {
        "items": [
            {
                "participationId": _PARTICIPATION_ID,
                "profileId": _PROFILE_ID,
                "role": "verifier",
                "state": "joined",
                "revision": 1,
                "joinedAtMs": 1_700_000_000_600,
                "leftAtMs": None,
            }
        ],
        "truncated": False,
    }
    routes: RouteResponseTable = {
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams"): (200, teams_body),
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/members"): (
            200,
            members_body,
        ),
    }

    with _build_client(routes, on_match=on_match) as client:
        session_headers = {"x-orchestration-session-id": _SESSION_ID}
        teams_resp = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams",
            params={"limit": "32"},
            headers=session_headers,
        )
        members_resp = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/members",
            params={"limit": "16"},
            headers=session_headers,
        )

    assert teams_resp.status_code == status.HTTP_200_OK
    assert teams_resp.json() == teams_body
    assert members_resp.status_code == status.HTTP_200_OK
    assert members_resp.json() == members_body
    assert captured == [
        (
            f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams",
            "limit=32",
            "Bearer operator-token",
            _SESSION_ID,
        ),
        (
            f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/members",
            "limit=16",
            "Bearer operator-token",
            _SESSION_ID,
        ),
    ]


def test_organization_routes_enforce_strict_schema_and_query_rejections() -> None:
    called: list[str] = []

    def fail_if_called(request: httpx.Request) -> None:
        called.append(request.url.path)

    invalid_get_cases: dict[str, str] = {
        "teams_over_limit": f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams?limit=257",
        "teams_unknown_query": f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams?extra=1",
        "teams_duplicate_limit": f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams?limit=1&limit=2",
        "nil_workspace_uuid": "/orchestrations/workspaces/00000000-0000-0000-0000-000000000000/teams",
        "uppercase_workspace_uuid": (
            "/orchestrations/workspaces/00000000-0000-7000-8000-0000000000AA/teams"
        ),
    }

    with _build_client({}, on_match=fail_if_called) as client:
        for label, url in invalid_get_cases.items():
            resp = client.get(url)
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label

    assert called == []


def test_removed_console_governance_routes_return_404() -> None:
    with _build_client({}) as client:
        for method, route in (
            ("GET", "/diagnostics/console/governance"),
            ("POST", "/diagnostics/console/governance/teams"),
            ("POST", "/diagnostics/console/governance/elections"),
            ("POST", "/diagnostics/console/governance/proposals"),
        ):
            resp = client.request(method, route)
            assert resp.status_code == status.HTTP_404_NOT_FOUND, (method, route)
