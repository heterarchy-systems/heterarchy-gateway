"""Contract tests for native Organization governance, recall and succession BFF routes."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_governance_test_builder import (
    DECISION_ID,
    MOTION_ID,
    ORGANIZATION_ID,
    REVIEW_DECISION_ID,
    SELECTION_ID,
    SELECTION_OPENED_MS,
    STATEMENT_TURN_A,
    TEAM_ID,
    captured_selection_wire,
    governance_wire,
    leadership_wire,
    motion_wire,
    owner_decision_wire,
    recall_review_decision_wire,
    recall_review_wire,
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
_MAX_GROUNDS_CHARS = 1_000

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


def _recall_body(*, grounds: JsonValue = None) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "motionId": MOTION_ID,
        "expectedLeadershipRevision": 2,
        "grounds": grounds,
    }
    return result


def _advance_reply(
    *,
    request_id: str = _REQUEST_ID,
    team_id: str = TEAM_ID,
    decided: JsonValue = None,
) -> dict[str, JsonValue]:
    decided_value: JsonValue = (
        {"kind": "RECALL", "outcome": "RECALLED"} if decided is None else decided
    )
    result: dict[str, JsonValue] = {
        "advance": {
            "requestId": request_id,
            "leaderReleased": False,
            "opened": {"kind": "SUCCESSOR_SELECTION", "id": SELECTION_ID},
            "launchedTurnIds": [STATEMENT_TURN_A],
            "skippedTurnIds": [],
            "decided": decided_value,
        },
        "governance": governance_wire(team_id=team_id, standing="SELECTION_OPEN"),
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
    padded_grounds = f"  {'g' * _MAX_GROUNDS_CHARS}\n"
    review_path = f"/owner-decisions/{REVIEW_DECISION_ID}/resolve"
    calls: dict[str, GovernanceCall] = {
        "governance_recall_review": (
            "GET",
            "",
            None,
            200,
            governance_wire(standing="RECALL_REVIEW"),
        ),
        "recall_open_with_grounds": (
            "POST",
            "/recalls/open",
            _recall_body(grounds=padded_grounds),
            201,
            _mutation_reply(motion=motion_wire(closed=False), recalled=False),
        ),
        "motion_agent_recall": (
            "GET",
            f"/motions/{MOTION_ID}",
            None,
            200,
            {"motion": motion_wire(closed=True)},
        ),
        "selection": (
            "GET",
            f"/successor-selections/{SELECTION_ID}",
            None,
            200,
            {"selection": selection_wire()},
        ),
        "advance_legacy_recall_invalidated": (
            "POST",
            "/advance",
            {"requestId": _REQUEST_ID},
            200,
            _advance_reply(decided={"kind": "RECALL", "outcome": "INVALIDATED"}),
        ),
        "resolve_retry": (
            "POST",
            f"/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(),
            200,
            {"decision": owner_decision_wire(resolved=True), "replayed": False},
        ),
        "resolve_replace": (
            "POST",
            review_path,
            _resolve_body(resolution="REPLACE"),
            200,
            {"decision": recall_review_decision_wire(resolution="REPLACE"), "replayed": False},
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


def test_removed_operator_and_successor_advance_routes_are_gone() -> None:
    motion_path = f"/motions/{MOTION_ID}"
    removed = (
        (f"{motion_path}/ballots/record", {"requestId": _REQUEST_ID}),
        (f"{motion_path}/close", {"requestId": _REQUEST_ID, "expectedLeadershipRevision": 2}),
        ("/successor-selections/advance", {"requestId": _REQUEST_ID}),
    )
    routes: RouteResponseTable = {
        ("POST", f"{_INTERNAL}{suffix}"): (200, {}) for suffix, _body in removed
    }
    captured: Captured = []

    with _build_client(routes, captured) as client:
        for suffix, body in removed:
            response = client.post(f"{_PUBLIC}{suffix}", json=body)
            assert response.status_code in {
                status.HTTP_404_NOT_FOUND,
                status.HTTP_405_METHOD_NOT_ALLOWED,
            }, suffix
    assert captured == []


def test_selection_read_round_trips_a_selection_captured_from_a_live_gateway() -> None:
    selection = captured_selection_wire()
    scope = (
        f"/organizations/{selection['organizationId']}/teams/{selection['teamId']}"
        f"/governance/successor-selections/{selection['selectionId']}"
    )
    reply: dict[str, JsonValue] = {"selection": selection}
    captured: Captured = []
    with _build_client({("GET", f"/internal/v1{scope}"): (200, reply)}, captured) as client:
        response = client.get(f"/orchestrations{scope}")

    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json() == reply
    assert len(captured) == 1


def test_governance_read_round_trips_each_successor_standing_shape() -> None:
    standings = (
        "OWNER_DECISION_DUE",
        "OWNER_DECISION_OPEN",
        "REOPEN_TIMER",
        "ORCHESTRATOR_KEPT",
        "TEAM_TOO_SMALL",
    )
    for standing in standings:
        reply = governance_wire(standing=standing)
        captured: Captured = []
        with _build_client({("GET", _INTERNAL): (200, reply)}, captured) as client:
            response = client.get(_PUBLIC)
        assert response.status_code == status.HTTP_200_OK, (standing, response.text)
        assert response.json() == reply, standing


def test_governance_requests_violating_the_contract_are_rejected_before_transport() -> None:
    recall_path = f"{_PUBLIC}/recalls/open"
    grounds_omitted = _recall_body()
    del grounds_omitted["grounds"]
    invalid_posts: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "grounds_key_omitted": (recall_path, grounds_omitted),
        "grounds_empty": (recall_path, _recall_body(grounds="")),
        "grounds_blank_after_trim": (recall_path, _recall_body(grounds=" \n\t ")),
        "grounds_over_limit_after_trim": (
            recall_path,
            _recall_body(grounds=f" {'g' * (_MAX_GROUNDS_CHARS + 1)} "),
        ),
        "grounds_not_a_string": (recall_path, _recall_body(grounds=7)),
        "recall_unknown_field": (recall_path, {**_recall_body(), "force": True}),
        "leadership_revision_zero": (
            recall_path,
            {**_recall_body(), "expectedLeadershipRevision": 0},
        ),
        "motion_id_not_canonical": (
            recall_path,
            {**_recall_body(), "motionId": _UPPERCASE_MOTION_ID},
        ),
        "resolution_outside_vocabulary": (
            f"{_PUBLIC}/owner-decisions/{DECISION_ID}/resolve",
            _resolve_body(resolution="VETO"),
        ),
        "advance_attestation_field": (
            f"{_PUBLIC}/advance",
            {"requestId": _REQUEST_ID, "outcome": "RECALLED"},
        ),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (path, body) in invalid_posts.items():
            response = client.post(path, json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label
    assert captured == []


def test_governance_failure_codes_pass_through_with_status_and_retry_claim() -> None:
    cases: dict[str, tuple[str, str, dict[str, JsonValue] | None, int, dict[str, JsonValue]]] = {
        "motion_not_found": (
            "GET",
            f"/motions/{MOTION_ID}",
            None,
            status.HTTP_404_NOT_FOUND,
            {"code": "MOTION_NOT_FOUND", "message": "no such motion", "retryable": False},
        ),
        "recall_review_open": (
            "POST",
            "/recalls/open",
            _recall_body(),
            status.HTTP_409_CONFLICT,
            {"code": "RECALL_REVIEW_OPEN", "message": "owner decides", "retryable": False},
        ),
        "selection_not_found": (
            "GET",
            f"/successor-selections/{SELECTION_ID}",
            None,
            status.HTTP_404_NOT_FOUND,
            {"code": "SELECTION_NOT_FOUND", "message": "no such selection", "retryable": False},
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
            _resolve_body(resolution="KEEP"),
            status.HTTP_409_CONFLICT,
            {
                "code": "OWNER_DECISION_NOT_RESOLVABLE",
                "message": "wrong answer for this kind",
                "retryable": False,
            },
        ),
        "committed_but_unconfirmed": (
            "POST",
            "/recalls/open",
            _recall_body(),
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


def _motion_with(**changes: JsonValue) -> dict[str, JsonValue]:
    motion = motion_wire(closed=True)
    motion.update(changes)
    result: dict[str, JsonValue] = {"motion": motion}
    return result


def _broken_motion_replies() -> dict[str, dict[str, JsonValue]]:
    """Motion reads that break the closed key set, a closed vocabulary or a pairing."""
    invalid_count_omitted = motion_wire(closed=True)
    del invalid_count_omitted["invalidCount"]
    unknown_act = motion_wire(closed=True)
    acts = unknown_act["ballotActs"]
    assert isinstance(acts, list) and isinstance(acts[0], dict)
    acts[0]["kind"] = "MAYBE"
    signal_without_origin = motion_wire(closed=False)
    proceedings = signal_without_origin["proceedings"]
    assert isinstance(proceedings, dict)
    signal_origin_only = {**proceedings, "origin": "SIGNAL"}
    unknown_turn_kind = motion_wire(closed=True)
    turns = unknown_turn_kind["turns"]
    assert isinstance(turns, list) and isinstance(turns[0], dict)
    turns[0]["subjectKind"] = "RECALL_VERDICT"
    result: dict[str, dict[str, JsonValue]] = {
        "motion_invalid_count_omitted": {"motion": invalid_count_omitted},
        "motion_act_kind_outside_vocabulary": {"motion": unknown_act},
        "motion_turn_kind_outside_vocabulary": {"motion": unknown_turn_kind},
        "motion_signal_origin_without_signal": _motion_with(proceedings=signal_origin_only),
        "motion_void_cause_outside_vocabulary": _motion_with(
            proceedings={**proceedings, "voidCause": "TIMEOUT"}
        ),
        "motion_of_another_team": {"motion": motion_wire(closed=True, team_id=_OTHER_TEAM_ID)},
        "motion_read_answers_another_motion": {
            "motion": motion_wire(closed=True, motion_id=_OTHER_MOTION_ID)
        },
    }
    return result


def _broken_governance_replies() -> dict[str, dict[str, JsonValue]]:
    """Governance reads that break the closed key set, a closed vocabulary or a pairing."""
    pending_omitted = governance_wire()
    omitted_state = pending_omitted["governance"]
    assert isinstance(omitted_state, dict)
    del omitted_state["pendingSignals"]
    policy_omitted = governance_wire()
    policy_state = policy_omitted["governance"]
    assert isinstance(policy_state, dict)
    policy = policy_state["successorPolicy"]
    assert isinstance(policy, dict)
    policy_state["successorPolicy"] = {
        key: value for key, value in policy.items() if key != "minMembersForLeader"
    }
    review_decision = recall_review_decision_wire()
    result: dict[str, dict[str, JsonValue]] = {
        "governance_pending_signals_omitted": pending_omitted,
        "governance_min_members_for_leader_omitted": policy_omitted,
        "governance_answers_another_team": governance_wire(team_id=_OTHER_TEAM_ID),
        "governance_standing_outside_vocabulary": _governance_with(
            standing="SELECTION_OPEN", successorStanding="ELECTION_OPEN"
        ),
        "decision_kind_outside_vocabulary": _governance_with(
            standing="RECALL_REVIEW",
            ownerDecision={**review_decision, "kind": "RECALL_APPEAL"},
        ),
        "decision_allowed_resolutions_of_another_kind": _governance_with(
            standing="RECALL_REVIEW",
            ownerDecision={**review_decision, "allowedResolutions": ["RETRY", "KEEP_ORCHESTRATOR"]},
        ),
        "decision_open_with_closed_at": _governance_with(
            standing="OWNER_DECISION_OPEN",
            ownerDecision={
                **owner_decision_wire(resolved=False),
                "closedAtMs": SELECTION_OPENED_MS,
            },
        ),
        "decision_resolved_without_resolution": _governance_with(
            standing="OWNER_DECISION_OPEN",
            ownerDecision={**owner_decision_wire(resolved=True), "resolution": None},
        ),
        "decision_stalled_without_opening_selection": _governance_with(
            standing="OWNER_DECISION_OPEN",
            ownerDecision={**owner_decision_wire(resolved=False), "openingSelectionId": None},
        ),
        "recall_review_without_owner_review": _governance_with(
            standing="RECALL_REVIEW", ownerReview=None
        ),
        "owner_review_without_recall_review": _governance_with(
            standing="OWNER_DECISION_OPEN", ownerReview=recall_review_wire()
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
    return result


def test_governance_replies_violating_the_strict_schema_or_identity_are_bad_gateway() -> None:
    unknown_criterion = selection_wire()
    statements = unknown_criterion["statements"]
    assert isinstance(statements, list) and isinstance(statements[0], dict)
    judgments = statements[0]["judgments"]
    assert isinstance(judgments, list) and isinstance(judgments[0], dict)
    judgments[0]["criterion"] = "VISION"
    motion = f"/motions/{MOTION_ID}"
    selection_path = f"/successor-selections/{SELECTION_ID}"
    resolve = f"/owner-decisions/{DECISION_ID}/resolve"
    broken: dict[str, tuple[str, str, JsonValue]] = {
        **{label: ("GET", motion, reply) for label, reply in _broken_motion_replies().items()},
        **{label: ("GET", "", reply) for label, reply in _broken_governance_replies().items()},
        "recall_open_reply_of_another_motion": (
            "POST",
            "/recalls/open",
            _mutation_reply(
                motion=motion_wire(closed=False, motion_id=_OTHER_MOTION_ID), recalled=False
            ),
        ),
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
        "advance_answers_another_request": (
            "POST",
            "/advance",
            _advance_reply(request_id=_OTHER_REQUEST_ID),
        ),
        "advance_governance_of_another_team": (
            "POST",
            "/advance",
            _advance_reply(team_id=_OTHER_TEAM_ID),
        ),
        "advance_outcome_of_another_kind": (
            "POST",
            "/advance",
            _advance_reply(decided={"kind": "RECALL", "outcome": "SELECTED"}),
        ),
        "advance_invalidated_for_a_selection": (
            "POST",
            "/advance",
            _advance_reply(decided={"kind": "SUCCESSOR_SELECTION", "outcome": "INVALIDATED"}),
        ),
        "advance_decided_kind_outside_vocabulary": (
            "POST",
            "/advance",
            _advance_reply(decided={"kind": "OWNER_DECISION", "outcome": "VOIDED"}),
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
        "/recalls/open": _recall_body(),
        "/advance": {"requestId": _REQUEST_ID},
        resolve: _resolve_body(),
    }
    for label, (method, suffix, reply) in broken.items():
        captured: Captured = []
        body = bodies[suffix] if method == "POST" else None
        with _build_client({(method, f"{_INTERNAL}{suffix}"): (200, reply)}, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label
