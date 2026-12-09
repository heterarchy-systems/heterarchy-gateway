"""Contract tests for native Organization governance and succession BFF routes."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_governance_test_builder import (
    DECISION_ID,
    MEMBER_A,
    MOTION_ID,
    ORGANIZATION_ID,
    SELECTION_ID,
    SELECTION_OPENED_MS,
    STATEMENT_TURN_A,
    TEAM_ID,
    governance_wire,
    leadership_wire,
    motion_wire,
    owner_decision_wire,
    selection_wire,
)

_REQUEST_ID = "00000000-0000-7000-8000-000000000499"
_OTHER_REQUEST_ID = "00000000-0000-7000-8000-000000000498"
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


def _advance_reply(*, request_id: str = _REQUEST_ID, team_id: str = TEAM_ID) -> JsonValue:
    result: JsonValue = {
        "advance": {
            "requestId": request_id,
            "openedSelectionId": None,
            "launchedTurnIds": [],
            "skippedTurnIds": [STATEMENT_TURN_A],
            "decidedOutcome": "NOT_SELECTED",
        },
        "governance": governance_wire(team_id=team_id, standing="OWNER_DECISION_OPEN"),
    }
    return result


def _governance_with(*, standing: str, **governance: JsonValue) -> dict[str, JsonValue]:
    """Build a governance read for a standing, then overwrite governance keys."""
    reply = governance_wire(standing=standing)
    state = reply["governance"]
    assert isinstance(state, dict)
    state.update(governance)
    result = reply
    return result


def _resolve_body(*, resolution: JsonValue = "RETRY") -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {"requestId": _REQUEST_ID, "resolution": resolution}
    return result


def test_governance_routes_forward_exact_requests_and_round_trip_strict_responses() -> None:
    open_recall = _mutation_reply(motion=motion_wire(closed=False), recalled=False)
    closed_recall = _mutation_reply(motion=motion_wire(closed=True), recalled=True)
    motion_path = f"/motions/{MOTION_ID}"
    resolve_path = f"/owner-decisions/{DECISION_ID}/resolve"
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
        "selection": (
            "GET",
            f"/successor-selections/{SELECTION_ID}",
            None,
            200,
            {"selection": selection_wire()},
        ),
        "advance": (
            "POST",
            "/successor-selections/advance",
            {"requestId": _REQUEST_ID},
            200,
            _advance_reply(),
        ),
        "resolve": (
            "POST",
            resolve_path,
            _resolve_body(),
            200,
            {"decision": owner_decision_wire(resolved=True), "replayed": False},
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


def test_governance_read_round_trips_each_successor_standing_shape() -> None:
    standings = ("OWNER_DECISION_DUE", "OWNER_DECISION_OPEN", "REOPEN_TIMER", "ORCHESTRATOR_KEPT")
    for standing in standings:
        reply = governance_wire(standing=standing)
        captured: Captured = []
        with _build_client({("GET", _INTERNAL): (200, reply)}, captured) as client:
            response = client.get(_PUBLIC)
        assert response.status_code == status.HTTP_200_OK, (standing, response.text)
        assert response.json() == reply, standing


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
        "resolution_outside_vocabulary": (
            f"{_PUBLIC}/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(resolution="VETO"),
        ),
        "advance_attestation_field": (
            f"{_PUBLIC}/successor-selections/advance",
            {"requestId": _REQUEST_ID, "outcome": "SELECTED"},
        ),
        "path_motion_id_not_a_uuid": (f"{_PUBLIC}/motions/motion-1/close", _close_body()),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (path, body) in invalid_posts.items():
            response = client.post(path, json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label
        removed_election = client.post(
            f"{_PUBLIC}/successor-elections/open",
            json={
                "requestId": _REQUEST_ID,
                "motionId": MOTION_ID,
                "expectedLeadershipRevision": 3,
                "nomineeParticipationId": MEMBER_A,
            },
        )
        assert removed_election.status_code in {
            status.HTTP_404_NOT_FOUND,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        }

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
        "selection_not_found": (
            "GET",
            f"/successor-selections/{SELECTION_ID}",
            None,
            status.HTTP_404_NOT_FOUND,
            {"code": "SELECTION_NOT_FOUND", "message": "no such selection", "retryable": False},
        ),
        "owner_decision_not_found": (
            "POST",
            f"/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(),
            status.HTTP_404_NOT_FOUND,
            {"code": "OWNER_DECISION_NOT_FOUND", "message": "no such decision", "retryable": False},
        ),
        "owner_decision_not_open": (
            "POST",
            f"/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(),
            status.HTTP_409_CONFLICT,
            {"code": "OWNER_DECISION_NOT_OPEN", "message": "superseded", "retryable": False},
        ),
        "owner_decision_not_resolvable": (
            "POST",
            f"/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(resolution="REINSTATE_VERIFIER"),
            status.HTTP_409_CONFLICT,
            {
                "code": "OWNER_DECISION_NOT_RESOLVABLE",
                "message": "wrong answer for this kind",
                "retryable": False,
            },
        ),
        "owner_decision_invalid_input": (
            "POST",
            f"/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(),
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"code": "INVALID_INPUT", "message": "owner decision resolution", "retryable": False},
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
    unknown_standing = _governance_with(
        standing="SELECTION_OPEN", successorStanding="ELECTION_OPEN"
    )
    policy_omitted = governance_wire()
    omitted_governance = policy_omitted["governance"]
    assert isinstance(omitted_governance, dict)
    del omitted_governance["successorPolicy"]
    pairing_violations: dict[str, dict[str, JsonValue]] = {
        "owner_decision_without_open_standing": _governance_with(
            standing="OWNER_DECISION_DUE", ownerDecision=owner_decision_wire(resolved=False)
        ),
        "open_standing_without_owner_decision": _governance_with(
            standing="OWNER_DECISION_OPEN", ownerDecision=None
        ),
        "waiting_standing_without_waiting": _governance_with(
            standing="REOPEN_TIMER", successorWaiting=None
        ),
        "waiting_without_waiting_standing": _governance_with(
            standing="NO_QUALIFIED_MEMBER",
            successorWaiting={"reason": "ORCHESTRATOR_KEPT", "reopenAtMs": None},
        ),
        "reopen_timer_without_time": _governance_with(
            standing="REOPEN_TIMER",
            successorWaiting={"reason": "REOPEN_TIMER", "reopenAtMs": None},
        ),
        "orchestrator_kept_with_time": _governance_with(
            standing="ORCHESTRATOR_KEPT",
            successorWaiting={"reason": "ORCHESTRATOR_KEPT", "reopenAtMs": SELECTION_OPENED_MS},
        ),
    }
    unknown_criterion = selection_wire()
    statements = unknown_criterion["statements"]
    assert isinstance(statements, list) and isinstance(statements[0], dict)
    judgments = statements[0]["judgments"]
    assert isinstance(judgments, list) and isinstance(judgments[0], dict)
    judgments[0]["criterion"] = "VISION"
    negative_release = selection_wire()
    turns = negative_release["turns"]
    assert isinstance(turns, list) and isinstance(turns[-1], dict)
    turns[-1]["releaseCount"] = -1
    close = f"/motions/{MOTION_ID}/close"
    selection_path = f"/successor-selections/{SELECTION_ID}"
    advance = "/successor-selections/advance"
    resolve = f"/owner-decisions/{DECISION_ID}/resolve"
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
        "governance_standing_outside_vocabulary": ("GET", "", unknown_standing),
        "governance_policy_omitted": ("GET", "", policy_omitted),
        **{label: ("GET", "", reply) for label, reply in pairing_violations.items()},
        "selection_of_another_team": (
            "GET",
            selection_path,
            {"selection": selection_wire(team_id=_OTHER_TEAM_ID)},
        ),
        "selection_read_answers_another_selection": (
            "GET",
            selection_path,
            {"selection": selection_wire(selection_id=_OTHER_MOTION_ID)},
        ),
        "selection_judgment_criterion_outside_vocabulary": (
            "GET",
            selection_path,
            {"selection": unknown_criterion},
        ),
        "turn_release_count_negative": (
            "GET",
            selection_path,
            {"selection": negative_release},
        ),
        "advance_answers_another_request": (
            "POST",
            advance,
            _advance_reply(request_id=_OTHER_REQUEST_ID),
        ),
        "advance_governance_of_another_team": (
            "POST",
            advance,
            _advance_reply(team_id=_OTHER_TEAM_ID),
        ),
        "resolve_answers_another_decision": (
            "POST",
            resolve,
            {
                "decision": owner_decision_wire(resolved=True, decision_id=_OTHER_MOTION_ID),
                "replayed": True,
            },
        ),
    }
    bodies: dict[str, dict[str, JsonValue]] = {
        close: _close_body(),
        advance: {"requestId": _REQUEST_ID},
        resolve: _resolve_body(),
    }
    for label, (method, suffix, reply) in broken.items():
        captured: Captured = []
        body = bodies[suffix] if method == "POST" else None
        with _build_client({(method, f"{_INTERNAL}{suffix}"): (200, reply)}, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label
