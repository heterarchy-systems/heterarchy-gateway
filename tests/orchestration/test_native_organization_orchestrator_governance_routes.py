"""Contract tests for Organization-level governance BFF routes: replacing the Orchestrator."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_orchestrator_test_builder import (
    DECISION_ID,
    DECISION_KINDS,
    LEADER_A,
    LEADER_A_PROFILE,
    LEADER_B,
    LEADER_B_PROFILE,
    LEADER_C,
    LEADER_C_PROFILE,
    MOTION_ID,
    ORCHESTRATOR,
    ORCHESTRATOR_PROFILE,
    ORGANIZATION_ID,
    PRIOR_MOTION_ID,
    SELECTION_ID,
    STATEMENT_TURN_A,
    STATEMENT_TURN_B,
    decision_wire,
    governance_wire,
    motion_wire,
    named,
    selection_wire,
)

_REQUEST_ID = "00000000-0000-7000-8000-000000000699"
_OTHER_REQUEST_ID = "00000000-0000-7000-8000-000000000698"
_OTHER_ID = "00000000-0000-7000-8000-000000000697"
_UPPERCASE_ID = "00000000-0000-7000-8000-0000000006AB"
_INTERNAL = f"/internal/v1/organizations/{ORGANIZATION_ID}/governance"
_PUBLIC = f"/orchestrations/organizations/{ORGANIZATION_ID}/governance"
_AUTH = "Bearer operator-token"
_MAX_GROUNDS_CHARS = 1_000
_MOTION = f"/motions/{MOTION_ID}"
_SELECTION = f"/selections/{SELECTION_ID}"
_RECALL = "/orchestrator-recall/open"
_ADVANCE = "/advance"
_RESOLVE = f"/owner-decisions/{DECISION_ID}/resolve"

type Captured = list[tuple[str, str, JsonValue | None, str | None]]
type Call = tuple[str, str, dict[str, JsonValue] | None, int, dict[str, JsonValue]]
type Edits = tuple[tuple[tuple[str | int, ...], JsonValue], ...]

_A = named(participation_id=LEADER_A, profile_id=LEADER_A_PROFILE, name="Ada")
_B = named(participation_id=LEADER_B, profile_id=LEADER_B_PROFILE, name="Bo")
_C = named(participation_id=LEADER_C, profile_id=LEADER_C_PROFILE, name=None)
_ORCHESTRATOR = named(participation_id=ORCHESTRATOR, profile_id=ORCHESTRATOR_PROFILE, name="Orla")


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


def _edit(reply: dict[str, JsonValue], edits: Edits) -> dict[str, JsonValue]:
    """Overwrite one value per (path, value) pair inside a wire fixture."""
    for path, value in edits:
        target: JsonValue = reply
        for key in path[:-1]:
            if isinstance(target, list) and isinstance(key, int):
                target = target[key]
            elif isinstance(target, dict) and isinstance(key, str):
                target = target[key]
            else:
                raise AssertionError(path)
        last = path[-1]
        assert isinstance(target, dict) and isinstance(last, str), path
        target[last] = value
    result = reply
    return result


def _recall_body(*, grounds: JsonValue = None) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "expectedSeatRevision": 2,
        "grounds": grounds,
    }
    return result


def _resolve_body(
    *, resolution: JsonValue = "KEEP_CURRENT", participation_id: JsonValue = None
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "resolution": resolution,
        "participationId": participation_id,
    }
    return result


def _recall_reply(
    *, opened_kind: str = "MOTION", organization_id: str = ORGANIZATION_ID
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "opened": {"kind": opened_kind, "id": MOTION_ID},
        "governance": governance_wire(organization_id=organization_id),
        "replayed": False,
    }
    return result


def _advance_reply(
    *,
    request_id: str = _REQUEST_ID,
    opened: JsonValue = None,
    decided: JsonValue = None,
    seated: JsonValue = None,
    subject: str = "none",
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "advance": {
            "requestId": request_id,
            "opened": opened,
            "launchedTurnIds": [STATEMENT_TURN_A],
            "skippedTurnIds": [],
            "decided": decided,
            "seated": seated,
        },
        "governance": governance_wire(subject=subject),
    }
    return result


def _round_trip(calls: dict[str, Call]) -> Captured:
    """Send every call through one client whose upstream answers each path once."""
    routes: RouteResponseTable = {
        (method, f"{_INTERNAL}{suffix}"): (reply_status, reply)
        for method, suffix, _body, reply_status, reply in calls.values()
    }
    captured: Captured = []
    with _build_client(routes, captured) as client:
        for label, (method, suffix, body, expected_status, expected) in calls.items():
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
            assert response.status_code == expected_status, (label, response.text)
            assert response.json() == expected, label
    result = captured
    return result


def test_routes_forward_exact_paths_and_bodies_and_round_trip_strict_replies() -> None:
    padded_grounds = f"  {'g' * _MAX_GROUNDS_CHARS}\n"
    calls: dict[str, Call] = {
        "governance_open_motion": ("GET", "", None, 200, governance_wire()),
        "motion": ("GET", _MOTION, None, 200, {"motion": motion_wire()}),
        "selection": ("GET", _SELECTION, None, 200, {"selection": selection_wire()}),
        "recall_open": (
            "POST",
            _RECALL,
            _recall_body(grounds=padded_grounds),
            201,
            _recall_reply(),
        ),
        "advance": (
            "POST",
            _ADVANCE,
            {"requestId": _REQUEST_ID},
            200,
            _advance_reply(
                opened={"kind": "OWNER_DECISION", "id": DECISION_ID},
                decided={"kind": "SELECTION", "id": SELECTION_ID, "outcome": "NOT_SELECTED"},
                subject="ORCHESTRATOR_APPOINTMENT",
            ),
        ),
        "resolve_appoint": (
            "POST",
            _RESOLVE,
            _resolve_body(resolution="APPOINT", participation_id=LEADER_A),
            200,
            {
                "decision": decision_wire(kind="ORCHESTRATOR_APPOINTMENT", resolution="APPOINT"),
                "replayed": False,
            },
        ),
    }

    captured = _round_trip(calls)

    assert captured == [
        (method, f"{_INTERNAL}{suffix}", body, _AUTH)
        for method, suffix, body, _status, _reply in calls.values()
    ]


def test_each_subject_decision_kind_and_advance_shape_round_trips() -> None:
    governance_subjects = ("selection", "none", *DECISION_KINDS)
    replies: list[Call] = [
        ("GET", "", None, 200, governance_wire(subject=subject)) for subject in governance_subjects
    ]
    replies += [
        (
            "POST",
            _ADVANCE,
            {"requestId": _REQUEST_ID},
            200,
            _advance_reply(
                decided={"kind": "SELECTION", "id": SELECTION_ID, "outcome": "SELECTED"},
                seated={
                    "seatRevision": 3,
                    "actor": {"participationId": LEADER_A, "profileId": LEADER_A_PROFILE},
                },
            ),
        ),
        (
            "POST",
            _RESOLVE,
            _resolve_body(resolution="REPLACE"),
            200,
            {
                "decision": decision_wire(kind="ORCHESTRATOR_REVIEW", resolution="REPLACE"),
                "replayed": True,
            },
        ),
        (
            "POST",
            _RESOLVE,
            _resolve_body(),
            200,
            {
                "decision": decision_wire(
                    kind="ORCHESTRATOR_SELECTION_STALLED", resolution="KEEP_CURRENT"
                ),
                "replayed": False,
            },
        ),
    ]
    for index, call in enumerate(replies):
        captured = _round_trip({f"shape_{index}": call})
        assert len(captured) == 1, index


def test_requests_violating_the_contract_are_rejected_before_transport() -> None:
    grounds_omitted = _recall_body()
    del grounds_omitted["grounds"]
    participation_omitted = _resolve_body()
    del participation_omitted["participationId"]
    invalid_posts: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "grounds_key_omitted": (_RECALL, grounds_omitted),
        "grounds_blank_after_trim": (_RECALL, _recall_body(grounds=" \n\t ")),
        "grounds_over_limit_after_trim": (
            _RECALL,
            _recall_body(grounds=f" {'g' * (_MAX_GROUNDS_CHARS + 1)} "),
        ),
        "seat_revision_zero": (_RECALL, {**_recall_body(), "expectedSeatRevision": 0}),
        "team_revision_field": (
            _RECALL,
            {"requestId": _REQUEST_ID, "expectedLeadershipRevision": 2, "grounds": None},
        ),
        "participation_key_omitted": (_RESOLVE, participation_omitted),
        "appoint_without_participation": (_RESOLVE, _resolve_body(resolution="APPOINT")),
        "participation_without_appoint": (_RESOLVE, _resolve_body(participation_id=LEADER_A)),
        "participation_not_canonical": (
            _RESOLVE,
            _resolve_body(resolution="APPOINT", participation_id=_UPPERCASE_ID),
        ),
        "resolution_of_team_vocabulary": (
            _RESOLVE,
            _resolve_body(resolution="KEEP_ORCHESTRATOR"),
        ),
        "advance_attestation_field": (_ADVANCE, {"requestId": _REQUEST_ID, "outcome": "REPLACE"}),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (suffix, body) in invalid_posts.items():
            response = client.post(f"{_PUBLIC}{suffix}", json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label
    assert captured == []


def test_upstream_rejections_pass_through_with_status_and_retry_claim() -> None:
    def error(code: str, *, retryable: bool = False) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] = {"code": code, "message": code, "retryable": retryable}
        return result

    cases: dict[str, tuple[str, str, dict[str, JsonValue] | None, int, dict[str, JsonValue]]] = {
        "organization_not_found": ("GET", "", None, 404, error("ORGANIZATION_NOT_FOUND")),
        "motion_not_found": ("GET", _MOTION, None, 404, error("MOTION_NOT_FOUND")),
        "selection_not_found": ("GET", _SELECTION, None, 404, error("SELECTION_NOT_FOUND")),
        "governance_open": (
            "POST",
            _RECALL,
            _recall_body(),
            409,
            error("ORCHESTRATOR_GOVERNANCE_OPEN"),
        ),
        "advance_unknown_organization": (
            "POST",
            _ADVANCE,
            {"requestId": _REQUEST_ID},
            404,
            error("ORGANIZATION_NOT_FOUND"),
        ),
        "not_a_listed_candidate": (
            "POST",
            _RESOLVE,
            _resolve_body(resolution="APPOINT", participation_id=LEADER_B),
            409,
            error("NOT_A_LISTED_CANDIDATE"),
        ),
        "committed_but_unconfirmed": (
            "POST",
            _RECALL,
            _recall_body(),
            409,
            error("COMMITTED_BUT_UNCONFIRMED", retryable=True),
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


def _governance(
    subject: str, *edits: tuple[tuple[str | int, ...], JsonValue]
) -> tuple[str, str, dict[str, JsonValue]]:
    result = ("GET", "", _edit(governance_wire(subject=subject), edits))
    return result


def _vocabulary_confusions() -> dict[str, tuple[str, str, dict[str, JsonValue]]]:
    """Team-level or sibling-list values that the Organization-level lists do not admit."""
    history = ("history",)
    result: dict[str, tuple[str, str, dict[str, JsonValue]]] = {
        "signal_kind_of_team_vocabulary": _governance(
            "motion", (("motion", "proceedings", "signal", "kind"), "POOR_MISSION_RESULT")
        ),
        "disqualified_reason_of_team_vocabulary": _governance(
            "motion", (("leaders", 0, "disqualifiedReason"), "EXCLUDED_INCUMBENT")
        ),
        "void_reason_of_team_vocabulary": _governance(
            "none", ((*history, "motions", 0, "voidReason"), "TEAM_RETIRED")
        ),
        "decision_kind_of_team_vocabulary": _governance(
            "none", ((*history, "decisions", 0, "kind"), "RECALL_REVIEW")
        ),
        "resolution_of_team_vocabulary": _governance(
            "none", ((*history, "decisions", 0, "resolution"), "KEEP_ORCHESTRATOR")
        ),
        "advance_opened_kind_of_team_vocabulary": (
            "POST",
            _ADVANCE,
            _advance_reply(opened={"kind": "SUCCESSOR_SELECTION", "id": SELECTION_ID}),
        ),
        "recall_opened_kind_of_advance_vocabulary": (
            "POST",
            _RECALL,
            _recall_reply(opened_kind="SELECTION"),
        ),
        "advance_decided_kind_of_opened_vocabulary": (
            "POST",
            _ADVANCE,
            _advance_reply(
                decided={"kind": "OWNER_DECISION", "id": DECISION_ID, "outcome": "VOIDED"}
            ),
        ),
        "advance_decided_outcome_of_team_vocabulary": (
            "POST",
            _ADVANCE,
            _advance_reply(decided={"kind": "MOTION", "id": MOTION_ID, "outcome": "INVALIDATED"}),
        ),
    }
    return result


def _seated_rank_two_selection() -> dict[str, JsonValue]:
    """A SELECTED round whose rank-1 candidate was DROPPED at seating, so rank 2 is seated."""
    selection = selection_wire()
    statements = selection["statements"]
    assert isinstance(statements, list) and isinstance(statements[0], dict)
    statements[1] = {
        **statements[0],
        "turnId": STATEMENT_TURN_B,
        "candidate": {"participationId": LEADER_B, "profileId": LEADER_B_PROFILE},
    }
    member_a = ("selection", "members", 0)
    member_b = ("selection", "members", 1)
    result = _edit(
        {"selection": selection},
        (
            (("selection", "state"), "CLOSED"),
            (("selection", "closedAtMs"), 1_700_203_000_000),
            (("selection", "outcome"), "SELECTED"),
            (("selection", "selected"), _B),
            (("selection", "countsAsFailedRound"), False),
            ((*member_a, "result"), "DROPPED"),
            ((*member_a, "rank"), 1),
            ((*member_b, "candidacy"), "STOOD"),
            ((*member_b, "verifierPool"), None),
            ((*member_b, "mayVerify"), None),
            ((*member_b, "result"), "ACCEPTED"),
            ((*member_b, "rank"), 2),
            ((*member_b, "selected"), True),
        ),
    )
    return result


def test_legitimate_amended_states_decode_and_round_trip() -> None:
    superseded: Edits = (
        (("state",), "SUPERSEDED"),
        (("closedAtMs",), 1_700_203_000_000),
    )
    kept = {
        "replacementId": _OTHER_ID,
        "seatRevision": 2,
        "state": "KEPT",
        "causeKind": "OWNER_DECISION",
        "causeId": DECISION_ID,
        "failedRounds": 0,
        "openedAtMs": 1_700_190_000_000,
        "closedAtMs": 1_700_195_000_000,
        "closedBy": {"kind": "OWNER_DECISION", "id": DECISION_ID},
    }
    voided_motion = _edit(
        {"motion": motion_wire(closed=True, motion_id=MOTION_ID)},
        (
            (("motion", "outcome"), "VOIDED"),
            (("motion", "voidReason"), "NOT_RUN"),
            (("motion", "tally"), None),
            (("motion", "proceedings", "voidCause"), "NOT_RUN"),
        ),
    )
    statements_phase = _edit(
        {"selection": selection_wire()},
        (
            (("selection", "phase"), "STATEMENTS"),
            (("selection", "verifier"), None),
            (("selection", "verificationStartedAtMs"), None),
        ),
    )
    accepted: dict[str, Call] = {
        "superseded_decision_resolve_reply": (
            "POST",
            _RESOLVE,
            _resolve_body(),
            200,
            {
                "decision": _edit(decision_wire(kind="ORCHESTRATOR_SELECTION_STALLED"), superseded),
                "replayed": True,
            },
        ),
        "superseded_decision_history_row": _governance_call(
            "none",
            (("history", "decisions", 0, "state"), "SUPERSEDED"),
            (("history", "decisions", 0, "resolution"), None),
            (("history", "decisions", 0, "countsAsRetention"), None),
        ),
        "kept_replacement_seated_with_open_vote": _governance_call(
            "motion", (("replacement",), kept)
        ),
        "statements_phase_without_verifier": ("GET", _SELECTION, None, 200, statements_phase),
        "no_vote_possible_without_thresholds": _governance_call(
            "none",
            (("policy", "votePossible"), False),
            (("policy", "requiredQuorum"), None),
            (("policy", "minimumYes"), None),
        ),
        "voided_not_run_motion_without_tally": ("GET", _MOTION, None, 200, voided_motion),
        "seated_rank_two_after_drop": (
            "GET",
            _SELECTION,
            None,
            200,
            _seated_rank_two_selection(),
        ),
    }
    for label, call in accepted.items():
        captured = _round_trip({label: call})
        assert len(captured) == 1, label


def _governance_call(subject: str, *edits: tuple[tuple[str | int, ...], JsonValue]) -> Call:
    result: Call = ("GET", "", None, 200, _edit(governance_wire(subject=subject), edits))
    return result


def _validator_breaks() -> dict[str, tuple[str, str, dict[str, JsonValue]]]:
    """One reply per single-response rule that a strict decoder enforces."""
    signal = ("motion", "proceedings", "signal")
    selection_closed: Edits = (
        (("selection", "state"), "CLOSED"),
        (("selection", "closedAtMs"), 1_700_200_100_000),
        (("selection", "outcome"), "VOIDED"),
        (("selection", "voidReason"), "NOT_RUN"),
        (("selection", "countsAsFailedRound"), True),
    )
    decision = ("ownerDecision",)
    review = "ORCHESTRATOR_REVIEW"
    result: dict[str, tuple[str, str, dict[str, JsonValue]]] = {
        "signal_facts_of_other_kind": _governance(
            "motion", ((*signal, "kind"), "VERIFIER_STANDING_LOST")
        ),
        "subject_on_electorate": _governance("motion", (("motion", "subject"), _A)),
        "opinion_from_non_elector": _governance(
            "motion", (("motion", "opinions", 0, "author"), _ORCHESTRATOR)
        ),
        "two_opinions_from_one_elector": _governance(
            "motion", (("motion", "opinions", 1, "author"), _A)
        ),
        "ballot_from_unresponsive_elector": _governance(
            "motion", (("motion", "ballotActs", 1, "voter"), _C)
        ),
        "exclusions_not_the_unresponsive": _governance("motion", (("motion", "exclusions"), [])),
        "electorate_count_not_counted": _governance("motion", (("motion", "electorateCount"), 3)),
        "tally_while_open": _governance(
            "motion",
            (
                ("motion", "tally"),
                {"yesCount": 1, "noCount": 1, "abstainCount": 0, "absentCount": 0},
            ),
        ),
        "void_reason_without_voided": _governance(
            "motion", (("motion", "voidReason"), "ORGANIZATION_ARCHIVED")
        ),
        "thresholds_without_possible_vote": _governance(
            "motion", (("policy", "votePossible"), False)
        ),
        "two_open_subjects": _governance(
            "motion", (("ownerDecision",), decision_wire(kind=review))
        ),
        "pending_standing_without_pending_row": _governance(
            "none", (("orchestrator", "standing"), "REPLACEMENT_PENDING")
        ),
        "selection_while_seated": _governance(
            "selection", (("orchestrator", "standing"), "SEATED"), (("replacement",), None)
        ),
        "statement_from_disqualified_member": _governance(
            "selection",
            (("selection", "members", 0, "disqualifiedReason"), "BELOW_MINIMUM_RATE"),
        ),
        "verifier_who_stood": _governance("selection", (("selection", "verifier"), _A)),
        "selected_not_accepted_first": _governance("selection", (("selection", "selected"), _B)),
        "selected_below_an_accepted_rank": (
            "GET",
            _SELECTION,
            _edit(
                _seated_rank_two_selection(),
                ((("selection", "members", 0, "result"), "ACCEPTED"),),
            ),
        ),
        "voided_round_counted_as_failed": (
            "GET",
            _SELECTION,
            _edit({"selection": selection_wire()}, selection_closed),
        ),
        "cause_of_another_kind": _governance(review, ((*decision, "cause"), "FAILED_ROUNDS")),
        "detail_of_another_kind": _governance(
            review, ((*decision, "stalled"), {"failedRounds": 1, "lastSelectionId": None})
        ),
        "allowed_resolution_of_another_kind": _governance(
            review, ((*decision, "allowedResolutions"), ["KEEP", "APPOINT"])
        ),
        "retention_while_open": _governance(review, ((*decision, "countsAsRetention"), True)),
        "summary_void_reason_without_voided": _governance(
            "none", (("history", "motions", 0, "voidReason"), "NOT_RUN")
        ),
        "summary_referred_round_counted_as_failed": _governance(
            "none", (("history", "selections", 0, "notSelectedReason"), "REFERRED_TO_OWNER")
        ),
        "summary_too_few_leaders_counted_as_retention": _governance(
            "none", (("history", "decisions", 0, "countsAsRetention"), True)
        ),
        "advance_outcome_of_another_kind": (
            "POST",
            _ADVANCE,
            _advance_reply(decided={"kind": "MOTION", "id": MOTION_ID, "outcome": "SELECTED"}),
        ),
    }
    return result


def _identity_breaks() -> dict[str, tuple[str, str, dict[str, JsonValue]]]:
    """Replies that answer another Organization, record or request."""
    review = "ORCHESTRATOR_REVIEW"
    result: dict[str, tuple[str, str, dict[str, JsonValue]]] = {
        "governance_of_another_organization": (
            "GET",
            "",
            governance_wire(organization_id=_OTHER_ID),
        ),
        "open_motion_of_another_organization": _governance(
            "motion", (("motion", "organizationId"), _OTHER_ID)
        ),
        "open_selection_of_another_organization": _governance(
            "selection", (("selection", "organizationId"), _OTHER_ID)
        ),
        "review_prior_motion_of_another_organization": _governance(
            review, (("ownerDecision", "review", "priorMotion", "organizationId"), _OTHER_ID)
        ),
        "motion_read_answers_another_motion": (
            "GET",
            _MOTION,
            {"motion": motion_wire(motion_id=PRIOR_MOTION_ID)},
        ),
        "motion_read_of_another_organization": (
            "GET",
            _MOTION,
            {"motion": motion_wire(organization_id=_OTHER_ID)},
        ),
        "selection_read_answers_another_selection": (
            "GET",
            _SELECTION,
            {"selection": selection_wire(selection_id=_OTHER_ID)},
        ),
        "recall_open_governance_of_another_organization": (
            "POST",
            _RECALL,
            _recall_reply(organization_id=_OTHER_ID),
        ),
        "advance_answers_another_request": (
            "POST",
            _ADVANCE,
            _advance_reply(request_id=_OTHER_REQUEST_ID),
        ),
        "resolve_answers_another_decision": (
            "POST",
            _RESOLVE,
            {
                "decision": decision_wire(
                    kind="ORCHESTRATOR_SELECTION_STALLED",
                    resolution="KEEP_CURRENT",
                    decision_id=_OTHER_ID,
                ),
                "replayed": True,
            },
        ),
    }
    return result


def test_replies_breaking_a_value_list_a_rule_or_an_identity_are_bad_gateway() -> None:
    broken = {**_vocabulary_confusions(), **_validator_breaks(), **_identity_breaks()}
    bodies: dict[str, dict[str, JsonValue]] = {
        _RECALL: _recall_body(),
        _ADVANCE: {"requestId": _REQUEST_ID},
        _RESOLVE: _resolve_body(),
    }
    for label, (method, suffix, reply) in broken.items():
        captured: Captured = []
        body = bodies[suffix] if method == "POST" else None
        reply_status = status.HTTP_201_CREATED if suffix == _RECALL else status.HTTP_200_OK
        routes: RouteResponseTable = {(method, f"{_INTERNAL}{suffix}"): (reply_status, reply)}
        with _build_client(routes, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label
