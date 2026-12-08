"""Contract tests for Orchestration Organization BFF routes and mock governance removal."""

from collections.abc import Callable

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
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


def _team_retire_response(
    *,
    workspace_id: str = _WORKSPACE_ID,
    team_id: str = _TEAM_ID,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "scope": _workspace_scope(workspace_id=workspace_id),
        "requestId": _REQUEST_ID,
        "teamId": team_id,
        "mutation": {
            "team": {
                "teamId": team_id,
                "workspaceId": workspace_id,
                "name": "Alpha",
                "purpose": "Verification lane",
                "state": "retired",
                "revision": 2,
                "createdBy": {
                    "key": "participant:alpha",
                    "displayName": "Alpha Lead",
                    "participationId": _PARTICIPATION_ID,
                    "profileId": _PROFILE_ID,
                    "participantId": _PARTICIPANT_ID,
                    "sessionId": _SESSION_ID,
                },
                "createdAtMs": 1_700_000_000_000,
                "updatedAtMs": 1_700_000_005_000,
                "formedAtMs": 1_700_000_001_000,
            },
            "membership": None,
            "initialMembers": [],
            "created": False,
            "replayed": False,
        },
    }
    return result


def _leadership_summary(
    *,
    workspace_id: str = _WORKSPACE_ID,
    team_id: str | None = None,
    state: str = "active",
    revision: int = 3,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "workspaceId": workspace_id,
        "activityId": None,
        "teamId": team_id,
        "state": state,
        "leadershipRevision": revision,
        "leaderParticipationId": _PARTICIPATION_ID,
        "leaderProfileId": _PROFILE_ID,
        "leaderParticipantId": _PARTICIPANT_ID,
        "leaderDisplayName": "Coordinator",
        "stabilizationUntilMs": None,
        "updatedAtMs": 1_700_000_005_000,
        "currentElection": {
            "electionId": _ELECTION_ID,
            "state": "closed_elected",
            "ballotDeadlineMs": 1_700_000_004_000,
            "deadlinePassed": True,
            "electorateSize": 5,
            "castYes": 4,
            "castNo": 0,
            "castAbstain": 1,
        },
    }
    return result


def _work_credit_snapshot(
    *,
    workspace_id: str = _WORKSPACE_ID,
    team_id: str | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "workspaceId": workspace_id,
        "teamId": team_id,
        "windowMs": 604_800_000,
        "perSubject": [
            {
                "kind": "workspace_participation",
                "subjectId": _PARTICIPATION_ID,
                "profileId": _PROFILE_ID,
                "sourceParticipantCount": 2,
                "totalCredits": 120,
                "entryCount": 3,
            }
        ],
        "totalCredits": 120,
        "subjectArithmeticMean": 120,
        "subjectMeanRemainderNumerator": 0,
        "meanSubjectCount": 1,
        "subjectTotalCredits": 120,
        "unattributedCount": 0,
        "fulfillmentCompleted": 3,
        "fulfillmentEvaluated": 4,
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


def test_team_retire_forwards_mutation_and_enforces_scope_fences() -> None:
    observed_bodies: list[JsonValue] = []

    def on_match(request: httpx.Request) -> None:
        observed_bodies.append(decode_json(request.content))

    expected_response = _team_retire_response()
    retire_body: dict[str, JsonValue] = {
        "scope": _workspace_scope(),
        "requestId": _REQUEST_ID,
        "teamId": _TEAM_ID,
        "expectedTeamRevision": 1,
    }
    routes: RouteResponseTable = {
        ("POST", f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire"): (
            200,
            expected_response,
        ),
    }

    with _build_client(routes, on_match=on_match) as client:
        ok = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire",
            json=retire_body,
        )
        mismatch_team = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire",
            json={**retire_body, "teamId": _OTHER_TEAM_ID},
        )
        mismatch_ws = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire",
            json={**retire_body, "scope": _workspace_scope(workspace_id=_OTHER_WORKSPACE_ID)},
        )

    assert ok.status_code == status.HTTP_200_OK
    assert ok.json() == expected_response
    assert observed_bodies == [retire_body]
    assert mismatch_team.status_code == status.HTTP_400_BAD_REQUEST
    assert mismatch_team.json()["code"] == "orchestration_invalid_request"
    assert mismatch_ws.status_code == status.HTTP_400_BAD_REQUEST
    assert mismatch_ws.json()["code"] == "orchestration_invalid_request"

    escaped_routes: RouteResponseTable = {
        ("POST", f"/internal/v1/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire"): (
            200,
            _team_retire_response(workspace_id=_OTHER_WORKSPACE_ID),
        ),
    }
    with _build_client(escaped_routes) as client:
        escaped = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire",
            json=retire_body,
        )
    assert escaped.status_code == status.HTTP_502_BAD_GATEWAY
    assert escaped.json()["code"] == "orchestration_invalid_payload"


def test_leadership_read_and_operator_failover_vacate_preserve_contracts_and_rejections() -> None:
    observed_requests: list[tuple[str, str, JsonValue | None]] = []

    def on_match(request: httpx.Request) -> None:
        body = decode_json(request.content) if request.content else None
        observed_requests.append((request.method, request.url.path, body))

    leadership_view: dict[str, JsonValue] = {
        "leadership": _leadership_summary(team_id=_TEAM_ID),
        "reviewHistory": {
            "entries": [
                {
                    "requestId": _REQUEST_ID,
                    "electionId": _ELECTION_ID,
                    "createdAtMs": 1_700_000_003_000,
                    "reasonPreview": "Latency review",
                    "phase": "resolved",
                }
            ],
            "nextCursor": _REVIEW_CURSOR_ID,
        },
    }
    failover_reply: dict[str, JsonValue] = {
        "record": {
            "workspaceId": _WORKSPACE_ID,
            "activityId": None,
            "teamId": _TEAM_ID,
            "state": "failover_required",
            "leaderParticipantId": _PARTICIPANT_ID,
            "leadershipRevision": 4,
            "stabilizationUntilMs": None,
            "updatedAtMs": 1_700_000_006_000,
        },
        "leadership": _leadership_summary(
            team_id=_TEAM_ID,
            state="failover_required",
            revision=4,
        ),
    }
    vacate_reply: dict[str, JsonValue] = {
        "record": {
            "workspaceId": _WORKSPACE_ID,
            "activityId": None,
            "teamId": None,
            "state": "vacant",
            "leaderParticipantId": None,
            "leadershipRevision": 5,
            "stabilizationUntilMs": None,
            "updatedAtMs": 1_700_000_007_000,
        },
        "leadership": None,
    }
    routes: RouteResponseTable = {
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership"): (200, leadership_view),
        ("POST", f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership/failover"): (
            200,
            failover_reply,
        ),
        ("POST", f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership/vacate"): (200, vacate_reply),
    }

    with _build_client(routes, on_match=on_match) as client:
        view_resp = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership",
            params={"teamId": _TEAM_ID, "reviewAfter": _REVIEW_CURSOR_ID, "limit": "12"},
        )
        failover_resp = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/failover",
            json={"teamId": _TEAM_ID, "expectedLeadershipRevision": 3},
        )
        vacate_resp = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/vacate",
            json={"expectedLeadershipRevision": 4},
        )

    assert view_resp.status_code == status.HTTP_200_OK
    assert view_resp.json() == leadership_view
    assert failover_resp.status_code == status.HTTP_200_OK
    assert failover_resp.json() == failover_reply
    assert vacate_resp.status_code == status.HTTP_200_OK
    assert vacate_resp.json() == vacate_reply
    assert observed_requests == [
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership", None),
        (
            "POST",
            f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership/failover",
            {"expectedLeadershipRevision": 3, "teamId": _TEAM_ID},
        ),
        (
            "POST",
            f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership/vacate",
            {"expectedLeadershipRevision": 4},
        ),
    ]

    rejection_cases: dict[str, tuple[int, dict[str, JsonValue]]] = {
        "non_operator_forbidden": (
            status.HTTP_403_FORBIDDEN,
            {"code": "FORBIDDEN", "message": "Operator authority required.", "retryable": False},
        ),
        "stale_revision_conflict": (
            status.HTTP_409_CONFLICT,
            {"code": "CONFLICT", "message": "Leadership revision mismatch.", "retryable": False},
        ),
    }
    for error_status, error_payload in rejection_cases.values():
        err_routes: RouteResponseTable = {
            ("POST", f"/internal/v1/workspaces/{_WORKSPACE_ID}/leadership/failover"): (
                error_status,
                error_payload,
            ),
        }
        with _build_client(err_routes) as client:
            rejected = client.post(
                f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/failover",
                json={"expectedLeadershipRevision": 3},
            )
        assert rejected.status_code == error_status
        assert rejected.json() == error_payload


def test_work_credit_scores_and_team_scores_preserve_snapshot_and_reject_scope_escape() -> None:
    workspace_snapshot = _work_credit_snapshot(team_id=None)
    team_snapshot = _work_credit_snapshot(team_id=_TEAM_ID)
    routes: RouteResponseTable = {
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/work-credits/scores"): (
            200,
            workspace_snapshot,
        ),
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/work-credits/team-scores"): (
            200,
            team_snapshot,
        ),
    }

    with _build_client(routes) as client:
        ws_resp = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/work-credits/scores",
            params={"nowMs": "1700000009000"},
        )
        team_resp = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/work-credits/team-scores",
            params={"teamId": _TEAM_ID, "nowMs": "1700000009000"},
        )

    assert ws_resp.status_code == status.HTTP_200_OK
    assert ws_resp.json() == workspace_snapshot
    assert team_resp.status_code == status.HTTP_200_OK
    assert team_resp.json() == team_snapshot

    escaped_routes: RouteResponseTable = {
        ("GET", f"/internal/v1/workspaces/{_WORKSPACE_ID}/work-credits/team-scores"): (
            200,
            _work_credit_snapshot(team_id=_OTHER_TEAM_ID),
        ),
    }
    with _build_client(escaped_routes) as client:
        escaped = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/work-credits/team-scores",
            params={"teamId": _TEAM_ID},
        )
    assert escaped.status_code == status.HTTP_502_BAD_GATEWAY
    assert escaped.json()["code"] == "orchestration_invalid_payload"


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
        "leadership_mutually_exclusive_scopes": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership"
            f"?activityId={_ACTIVITY_ID}&teamId={_TEAM_ID}"
        ),
        "leadership_over_history_limit": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership?limit=65"
        ),
        "work_credit_team_scores_missing_team_id": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/work-credits/team-scores"
        ),
    }
    invalid_post_cases: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "failover_extra_field": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/failover",
            {"expectedLeadershipRevision": 1, "unknownField": True},
        ),
        "failover_bool_revision": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/failover",
            {"expectedLeadershipRevision": True},
        ),
        "failover_zero_revision": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/failover",
            {"expectedLeadershipRevision": 0},
        ),
        "vacate_mutually_exclusive_scopes": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/leadership/vacate",
            {
                "activityId": _ACTIVITY_ID,
                "teamId": _TEAM_ID,
                "expectedLeadershipRevision": 2,
            },
        ),
        "retire_extra_field": (
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/teams/{_TEAM_ID}/retire",
            {
                "scope": _workspace_scope(),
                "requestId": _REQUEST_ID,
                "teamId": _TEAM_ID,
                "expectedTeamRevision": 1,
                "extra": "nope",
            },
        ),
    }

    with _build_client({}, on_match=fail_if_called) as client:
        for label, url in invalid_get_cases.items():
            resp = client.get(url)
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label
        for label, (url, body) in invalid_post_cases.items():
            resp = client.post(url, json=body)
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
