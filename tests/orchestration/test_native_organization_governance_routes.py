"""Contract tests for native Organization governance BFF routes (organization slice-3 v1.1)."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_governance_test_builder import (
    MEMBER_A,
    MEMBER_B,
    MOTION_ID,
    ORGANIZATION_ID,
    TEAM_ID,
    governance_wire,
    leadership_wire,
    motion_wire,
)

_REQUEST_ID = "00000000-0000-7000-8000-000000000499"
_ELECTION_ID = "00000000-0000-7000-8000-000000000498"
_OTHER_TEAM_ID = "00000000-0000-7000-8000-000000000497"
_OTHER_MOTION_ID = "00000000-0000-7000-8000-000000000496"
_UPPERCASE_MOTION_ID = "00000000-0000-7000-8000-0000000004AB"
_INTERNAL = f"/internal/v1/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/governance"
_PUBLIC = f"/orchestrations/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/governance"
_AUTH = "Bearer operator-token"

type Captured = list[tuple[str, str, JsonValue | None, str | None]]
type GovernanceCall = tuple[str, str, dict[str, JsonValue] | None, int, JsonValue]


def _build_client(routes: RouteResponseTable, captured: Captured) -> TestClient:
    def on_match(request: httpx.Request) -> None:
        body = decode_json(request.content) if request.content else None
        captured.append(
            (request.method, request.url.path, body, request.headers.get("authorization"))
        )

    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": _AUTH})
    result = client
    return result


def _mutation_reply(*, motion: dict[str, JsonValue], recalled: bool) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "motion": motion,
        "leadership": leadership_wire(recalled=recalled),
        "replayed": False,
    }
    return result


def _ballot_body(*, choice: JsonValue = "YES") -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "voterParticipationId": MEMBER_A,
        "choice": choice,
    }
    return result


def _close_body(*, revision: JsonValue = 2) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "expectedLeadershipRevision": revision,
    }
    return result


def test_governance_routes_forward_exact_requests_and_round_trip_strict_responses() -> None:
    open_recall = _mutation_reply(motion=motion_wire(closed=False), recalled=False)
    closed_recall = _mutation_reply(motion=motion_wire(closed=True), recalled=True)
    open_election = _mutation_reply(
        motion=motion_wire(closed=False, motion_id=_ELECTION_ID), recalled=True
    )
    motion_path = f"/motions/{MOTION_ID}"
    calls: dict[str, GovernanceCall] = {
        "governance": ("GET", "", None, 200, governance_wire()),
        "recall_open": (
            "POST",
            "/recalls/open",
            {"requestId": _REQUEST_ID, "motionId": MOTION_ID, "expectedLeadershipRevision": 2},
            201,
            open_recall,
        ),
        "motion": ("GET", motion_path, None, 200, {"motion": motion_wire(closed=True)}),
        "ballot": ("POST", f"{motion_path}/ballots/record", _ballot_body(), 200, open_recall),
        "close": ("POST", f"{motion_path}/close", _close_body(), 200, closed_recall),
        "successor_open": (
            "POST",
            "/successor-elections/open",
            {
                "requestId": _REQUEST_ID,
                "motionId": _ELECTION_ID,
                "expectedLeadershipRevision": 3,
                "nomineeParticipationId": MEMBER_B,
            },
            201,
            open_election,
        ),
    }
    routes: RouteResponseTable = {
        (method, f"{_INTERNAL}{suffix}"): (reply_status, reply)
        for method, suffix, _body, reply_status, reply in calls.values()
    }
    captured: Captured = []

    with _build_client(routes, captured) as client:
        for label, (method, suffix, body, expected_status, expected_body) in calls.items():
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
            assert response.status_code == expected_status, (label, response.text)
            assert response.json() == expected_body, label

    assert captured == [
        (method, f"{_INTERNAL}{suffix}", body, _AUTH)
        for method, suffix, body, _status, _reply in calls.values()
    ]


def test_governance_requests_violating_the_contract_are_rejected_before_transport() -> None:
    motion_path = f"{_PUBLIC}/motions/{MOTION_ID}"
    invalid_posts: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "unknown_field": (
            f"{motion_path}/close",
            {**_close_body(), "force": True},
        ),
        "choice_lowercase": (f"{motion_path}/ballots/record", _ballot_body(choice="yes")),
        "choice_outside_vocabulary": (
            f"{motion_path}/ballots/record",
            _ballot_body(choice="ABSENT"),
        ),
        "leadership_revision_zero": (f"{motion_path}/close", _close_body(revision=0)),
        "leadership_revision_string": (f"{motion_path}/close", _close_body(revision="2")),
        "motion_id_not_canonical": (
            f"{_PUBLIC}/recalls/open",
            {
                "requestId": _REQUEST_ID,
                "motionId": _UPPERCASE_MOTION_ID,
                "expectedLeadershipRevision": 2,
            },
        ),
        "nominee_omitted": (
            f"{_PUBLIC}/successor-elections/open",
            {"requestId": _REQUEST_ID, "motionId": MOTION_ID, "expectedLeadershipRevision": 3},
        ),
        "path_motion_id_not_a_uuid": (f"{_PUBLIC}/motions/motion-1/close", _close_body()),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (path, body) in invalid_posts.items():
            response = client.post(path, json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label

    assert captured == []


def test_governance_failure_codes_pass_through_with_status_and_retry_claim() -> None:
    motion_path = f"/motions/{MOTION_ID}"
    cases: dict[str, tuple[str, str, dict[str, JsonValue] | None, int, dict[str, JsonValue]]] = {
        "motion_not_found": (
            "GET",
            motion_path,
            None,
            status.HTTP_404_NOT_FOUND,
            {"code": "MOTION_NOT_FOUND", "message": "no such motion", "retryable": False},
        ),
        "deadline_not_reached": (
            "POST",
            f"{motion_path}/close",
            _close_body(),
            status.HTTP_409_CONFLICT,
            {"code": "MOTION_DEADLINE_NOT_REACHED", "message": "wait", "retryable": False},
        ),
        "voter_not_in_electorate": (
            "POST",
            f"{motion_path}/ballots/record",
            _ballot_body(),
            status.HTTP_409_CONFLICT,
            {"code": "VOTER_NOT_IN_ELECTORATE", "message": "frozen at open", "retryable": False},
        ),
        "committed_but_unconfirmed": (
            "POST",
            "/recalls/open",
            {"requestId": _REQUEST_ID, "motionId": MOTION_ID, "expectedLeadershipRevision": 2},
            status.HTTP_409_CONFLICT,
            {
                "code": "COMMITTED_BUT_UNCONFIRMED",
                "message": "read back with the same requestId",
                "retryable": True,
            },
        ),
    }
    for label, (method, suffix, body, error_status, error_body) in cases.items():
        captured: Captured = []
        routes: RouteResponseTable = {(method, f"{_INTERNAL}{suffix}"): (error_status, error_body)}
        with _build_client(routes, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == error_status, label
        assert response.json() == error_body, label
        assert len(captured) == 1, label


def test_governance_replies_violating_the_strict_schema_or_identity_are_bad_gateway() -> None:
    missing_tally = motion_wire(closed=True)
    del missing_tally["tally"]
    unknown_outcome = motion_wire(closed=True)
    unknown_outcome["outcome"] = "PASSED"
    revision_three = motion_wire(closed=True)
    revision_three["revision"] = 3
    close = f"/motions/{MOTION_ID}/close"
    broken: dict[str, tuple[str, str, JsonValue]] = {
        "tally_key_omitted": ("POST", close, _mutation_reply(motion=missing_tally, recalled=True)),
        "outcome_outside_vocabulary": (
            "POST",
            close,
            _mutation_reply(motion=unknown_outcome, recalled=True),
        ),
        "revision_outside_contract": (
            "POST",
            close,
            _mutation_reply(motion=revision_three, recalled=True),
        ),
        "motion_of_another_team": (
            "POST",
            close,
            _mutation_reply(motion=motion_wire(closed=True, team_id=_OTHER_TEAM_ID), recalled=True),
        ),
        "read_answers_another_motion": (
            "GET",
            f"/motions/{MOTION_ID}",
            {"motion": motion_wire(closed=True, motion_id=_OTHER_MOTION_ID)},
        ),
        "governance_answers_another_team": ("GET", "", governance_wire(team_id=_OTHER_TEAM_ID)),
    }
    for label, (method, suffix, reply) in broken.items():
        captured: Captured = []
        body = _close_body() if method == "POST" else None
        with _build_client({(method, f"{_INTERNAL}{suffix}"): (200, reply)}, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label
