"""Contract tests for native Organization Mission BFF routes (frozen organization slice-2)."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable
from tests.shared.organization_mission_test_builder import (
    DAG_RUN_ID,
    DISPOSITION_B,
    EVIDENCE_A,
    MISSION_ID,
    OBLIGATION_A,
    OBLIGATION_B,
    ORCHESTRATOR_PARTICIPATION,
    ORGANIZATION_ID,
    PARTICIPATION_A,
    PLAN_ID,
    SUBMISSION_A,
    T1_MS,
    T2_MS,
    TEAM_ID,
    VERDICT_A,
    leadership_wire,
    mission_list_wire,
    mission_wire,
)

_REQUEST_ID = "00000000-0000-7000-8000-000000000399"
_OTHER_TEAM_ID = "00000000-0000-7000-8000-000000000398"
_UPPERCASE_ORGANIZATION_ID = "00000000-0000-7000-8000-0000000003AB"
_OTHER_MISSION_ID = "00000000-0000-7000-8000-000000000397"
_INTERNAL = f"/internal/v1/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/missions"
_PUBLIC = f"/orchestrations/organizations/{ORGANIZATION_ID}/teams/{TEAM_ID}/missions"
_AUTH = "Bearer operator-token"

type Captured = list[tuple[str, str, JsonValue | None, str | None]]
type MissionCall = tuple[str, str, dict[str, JsonValue] | None, int, JsonValue]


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


def _mutation_reply(*, decided: bool, replayed: bool = False) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "mission": mission_wire(decided=decided),
        "leadership": leadership_wire(selected=decided),
        "replayed": replayed,
    }
    return result


def _publish_body(
    *, obligation_count: int = 2, candidate_count: int = 1, weight: JsonValue = 3
) -> dict[str, JsonValue]:
    obligations: list[JsonValue] = [
        {
            "obligationId": f"00000000-0000-7000-8000-{index:012d}",
            "assigneeParticipationId": PARTICIPATION_A,
            "weight": weight,
            "acceptanceCriteria": "Parser passes the corpus",
        }
        for index in range(1, obligation_count + 1)
    ]
    candidates: list[JsonValue] = [
        f"00000000-0000-7000-8000-{index:012d}" for index in range(500, 500 + candidate_count)
    ]
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "planId": PLAN_ID,
        "expectedPlanRevision": 0,
        "t1SubmissionCutoffMs": T1_MS,
        "t2CheckpointMs": T2_MS,
        "candidateParticipationIds": candidates,
        "obligations": obligations,
    }
    return result


def _verdict_body(*, verdict: str, submission_id: str | None) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "verdictId": VERDICT_A,
        "obligationId": OBLIGATION_A,
        "expectedVerdictSequence": 0,
        "verdict": verdict,
        "submissionId": submission_id,
        "verifierParticipationId": ORCHESTRATOR_PARTICIPATION,
        "rationale": "Corpus green",
    }
    return result


def _evaluate_body(*, revalidated: list[JsonValue] | None) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "dispositionId": DISPOSITION_B,
        "expectedFactRevision": 6,
        "expectedLeadershipRevision": 1,
        "revalidatedEligibleCandidateIds": revalidated,
    }
    return result


def test_mission_routes_forward_exact_requests_and_round_trip_strict_responses() -> None:
    open_reply = _mutation_reply(decided=False)
    decided_reply = _mutation_reply(decided=True)
    replayed_reply = _mutation_reply(decided=True, replayed=True)
    legacy_mission = mission_wire()
    legacy_plan = legacy_mission["plan"]
    assert isinstance(legacy_plan, dict)
    legacy_obligations = legacy_plan["obligations"]
    assert isinstance(legacy_obligations, list) and isinstance(legacy_obligations[0], dict)
    legacy_obligations[0]["weight"] = 1000  # stored before weights became 1..=5 stars
    read_reply: dict[str, JsonValue] = {"mission": legacy_mission}
    list_reply = mission_list_wire()
    candidate = f"{MISSION_ID}/candidates/{PARTICIPATION_A}"
    calls: dict[str, MissionCall] = {
        "list": ("GET", "", None, 200, list_reply),
        "create": (
            "POST",
            "/create",
            {"requestId": _REQUEST_ID, "missionId": MISSION_ID, "purpose": "Ship the parser"},
            201,
            open_reply,
        ),
        "read": ("GET", f"/{MISSION_ID}", None, 200, read_reply),
        "close": ("POST", f"/{MISSION_ID}/close", {"requestId": _REQUEST_ID}, 200, open_reply),
        "publish": (
            "POST",
            f"/{MISSION_ID}/plan/publish",
            _publish_body(weight=5),
            200,
            open_reply,
        ),
        "start": (
            "POST",
            f"/{MISSION_ID}/plan/start",
            {"requestId": _REQUEST_ID, "expectedPlanRevision": 1},
            200,
            open_reply,
        ),
        "submission": (
            "POST",
            f"/{MISSION_ID}/submissions/record",
            {
                "requestId": _REQUEST_ID,
                "submissionId": SUBMISSION_A,
                "obligationId": OBLIGATION_A,
                "summary": "Parser done",
                "dagRunId": None,
            },
            200,
            open_reply,
        ),
        "verdict": (
            "POST",
            f"/{MISSION_ID}/verdicts/record",
            _verdict_body(verdict="CONFIRMED_UNFULFILLED", submission_id=None),
            200,
            open_reply,
        ),
        "candidate_response": (
            "POST",
            f"/{candidate}/responses/record",
            {"requestId": _REQUEST_ID, "response": "DECLINED"},
            200,
            open_reply,
        ),
        "candidate_evidence": (
            "POST",
            f"/{candidate}/evidence/record",
            {
                "requestId": _REQUEST_ID,
                "evidenceId": EVIDENCE_A,
                "kind": "SUBSTANTIVE_WORK",
                "summary": "Shipped the parser",
                "submissionId": SUBMISSION_A,
                "dagRunId": DAG_RUN_ID,
            },
            200,
            open_reply,
        ),
        "evaluate": (
            "POST",
            f"/{MISSION_ID}/dispositions/evaluate",
            _evaluate_body(revalidated=None),
            200,
            decided_reply,
        ),
        "replan": (
            "POST",
            f"/{MISSION_ID}/dispositions/replan",
            {
                "requestId": _REQUEST_ID,
                "dispositionId": DISPOSITION_B,
                "expectedFactRevision": 6,
                "reason": "Scope changed",
            },
            200,
            replayed_reply,
        ),
    }
    routes: RouteResponseTable = {
        (method, f"{_INTERNAL}{suffix}"): (reply_status, reply)
        for method, suffix, _body, reply_status, reply in calls.values()
    }
    explicit_empty_set = _evaluate_body(revalidated=[])
    captured: Captured = []

    with _build_client(routes, captured) as client:
        for label, (method, suffix, body, expected_status, expected_body) in calls.items():
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
            assert response.status_code == expected_status, (label, response.text)
            assert response.json() == expected_body, label
        empty_set_response = client.post(
            f"{_PUBLIC}/{MISSION_ID}/dispositions/evaluate", json=explicit_empty_set
        )
        assert empty_set_response.status_code == status.HTTP_200_OK

    expected_forwarding = [
        (method, f"{_INTERNAL}{suffix}", body, _AUTH)
        for method, suffix, body, _status, _reply in calls.values()
    ]
    expected_forwarding.append(
        ("POST", f"{_INTERNAL}/{MISSION_ID}/dispositions/evaluate", explicit_empty_set, _AUTH)
    )
    assert captured == expected_forwarding


def test_mission_requests_violating_contract_bounds_are_rejected_before_transport() -> None:
    multibyte_purpose = "가" * 342  # 342 chars, 1026 UTF-8 bytes
    nine_candidates: list[JsonValue] = [
        f"00000000-0000-7000-8000-{index:012d}" for index in range(600, 609)
    ]
    invalid_posts: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "verdict_accepted_without_submission": (
            f"{_PUBLIC}/{MISSION_ID}/verdicts/record",
            _verdict_body(verdict="ACCEPTED", submission_id=None),
        ),
        "verdict_unfulfilled_citing_submission": (
            f"{_PUBLIC}/{MISSION_ID}/verdicts/record",
            _verdict_body(verdict="CONFIRMED_UNFULFILLED", submission_id=SUBMISSION_A),
        ),
        "weight_zero": (f"{_PUBLIC}/{MISSION_ID}/plan/publish", _publish_body(weight=0)),
        "weight_numeric_string": (
            f"{_PUBLIC}/{MISSION_ID}/plan/publish",
            _publish_body(weight="3"),
        ),
        "weight_float": (f"{_PUBLIC}/{MISSION_ID}/plan/publish", _publish_body(weight=3.0)),
        "weight_above_five_stars": (
            f"{_PUBLIC}/{MISSION_ID}/plan/publish",
            _publish_body(weight=6),
        ),
        "thirty_three_obligations": (
            f"{_PUBLIC}/{MISSION_ID}/plan/publish",
            _publish_body(obligation_count=33),
        ),
        "nine_candidates": (
            f"{_PUBLIC}/{MISSION_ID}/plan/publish",
            _publish_body(candidate_count=9),
        ),
        "nine_revalidated_candidates": (
            f"{_PUBLIC}/{MISSION_ID}/dispositions/evaluate",
            _evaluate_body(revalidated=nine_candidates),
        ),
        "purpose_over_1024_bytes": (
            f"{_PUBLIC}/create",
            {"requestId": _REQUEST_ID, "missionId": MISSION_ID, "purpose": multibyte_purpose},
        ),
        "submission_dag_run_key_omitted": (
            f"{_PUBLIC}/{MISSION_ID}/submissions/record",
            {
                "requestId": _REQUEST_ID,
                "submissionId": SUBMISSION_A,
                "obligationId": OBLIGATION_B,
                "summary": "Docs",
            },
        ),
        "organization_id_not_canonical": (
            f"/orchestrations/organizations/{_UPPERCASE_ORGANIZATION_ID}/teams/{TEAM_ID}/missions"
            "/create",
            {"requestId": _REQUEST_ID, "missionId": MISSION_ID, "purpose": "Ship"},
        ),
        "team_id_not_a_uuid": (
            f"/orchestrations/organizations/{ORGANIZATION_ID}/teams/team-1/missions"
            f"/{MISSION_ID}/close",
            {"requestId": _REQUEST_ID},
        ),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (path, body) in invalid_posts.items():
            response = client.post(path, json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label

    assert captured == []


def test_mission_failure_codes_pass_through_with_status_and_retry_claim() -> None:
    cases: dict[str, tuple[str, str, dict[str, JsonValue] | None, int, dict[str, JsonValue]]] = {
        "mission_not_found": (
            "GET",
            f"/{MISSION_ID}",
            None,
            status.HTTP_404_NOT_FOUND,
            {"code": "MISSION_NOT_FOUND", "message": "no such mission", "retryable": False},
        ),
        "stale_leadership_revision": (
            "POST",
            f"/{MISSION_ID}/dispositions/evaluate",
            _evaluate_body(revalidated=[PARTICIPATION_A]),
            status.HTTP_409_CONFLICT,
            {"code": "STALE_LEADERSHIP_REVISION", "message": "revision 2", "retryable": False},
        ),
        "committed_but_unconfirmed": (
            "POST",
            f"/{MISSION_ID}/verdicts/record",
            _verdict_body(verdict="ACCEPTED", submission_id=SUBMISSION_A),
            status.HTTP_503_SERVICE_UNAVAILABLE,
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


def test_mission_replies_violating_the_strict_schema_or_identity_are_bad_gateway() -> None:
    missing_tied_ids = _mutation_reply(decided=True)
    mission = missing_tied_ids["mission"]
    assert isinstance(mission, dict)
    plan = mission["plan"]
    assert isinstance(plan, dict)
    dispositions = plan["dispositions"]
    assert isinstance(dispositions, list)
    first_disposition = dispositions[0]
    assert isinstance(first_disposition, dict)
    del first_disposition["tiedCandidateParticipationIds"]
    lowercase_state = _mutation_reply(decided=False)
    open_mission = lowercase_state["mission"]
    assert isinstance(open_mission, dict)
    open_mission["state"] = "open"
    string_weight = _mutation_reply(decided=True)
    weighted_mission = string_weight["mission"]
    assert isinstance(weighted_mission, dict)
    weighted_plan = weighted_mission["plan"]
    assert isinstance(weighted_plan, dict)
    ledger = weighted_plan["ledger"]
    assert isinstance(ledger, list) and isinstance(ledger[0], dict)
    performance = ledger[0]["performance"]
    assert isinstance(performance, dict)
    performance["acceptedWeight"] = "3"
    evaluate = f"/{MISSION_ID}/dispositions/evaluate"
    broken: dict[str, tuple[str, str, JsonValue]] = {
        "disposition_missing_tied_ids": ("POST", evaluate, missing_tied_ids),
        "lowercase_mission_state": ("POST", evaluate, lowercase_state),
        "string_performance_weight": ("POST", evaluate, string_weight),
        "mission_of_another_team": (
            "POST",
            evaluate,
            {
                "mission": mission_wire(team_id=_OTHER_TEAM_ID),
                "leadership": leadership_wire(selected=True),
                "replayed": False,
            },
        ),
        "read_answers_another_mission": (
            "GET",
            f"/{MISSION_ID}",
            {"mission": mission_wire(mission_id=_OTHER_MISSION_ID)},
        ),
        "list_answers_another_team": ("GET", "", mission_list_wire(team_id=_OTHER_TEAM_ID)),
    }
    for label, (method, suffix, reply) in broken.items():
        captured: Captured = []
        body = _evaluate_body(revalidated=None) if method == "POST" else None
        with _build_client({(method, f"{_INTERNAL}{suffix}"): (200, reply)}, captured) as client:
            response = client.request(method, f"{_PUBLIC}{suffix}", json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label
