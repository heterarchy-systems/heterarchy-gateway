"""Builder-based regressions for Orchestration DAG-run structured event contracts."""

import httpx
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000101"
_RUN_ID = "00000000-0000-0000-0000-000000000102"
_EVENT_ID = "00000000-0000-0000-0000-000000000103"
_OTHER_EVENT_ID = "00000000-0000-0000-0000-000000000104"
_AUTHOR_ID = "00000000-0000-0000-0000-000000000107"
_VERIFIER_ID = "00000000-0000-0000-0000-000000000108"
_OTHER_VERIFIER_ID = "00000000-0000-0000-0000-000000000109"
_REQUEST_ID = "00000000-0000-0000-0000-000000000110"
_OTHER_REQUEST_ID = "00000000-0000-0000-0000-000000000111"
_PANEL_ID = "00000000-0000-0000-0000-000000000112"
_OTHER_PANEL_ID = "00000000-0000-0000-0000-000000000113"
_DIGEST = "1" + "0" * 63
_ZERO_DIGEST = "0" * 64
_BASE_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}"
_BASE_TEMPLATE = "/orchestrations/workspaces/{workspace_id}/dag-runs/{dag_run_id}"


def _event_payload(
    *,
    event_id: str = _EVENT_ID,
    workspace_id: str = _WORKSPACE_ID,
    dag_run_id: str = _RUN_ID,
    seq: int | bool = 1,
    author_member_id: str | None = None,
    author_epoch: int | None = None,
    body: str = "Structured event update",
) -> JsonObject:
    """Build a fresh canonical source event with legal skip fields omitted."""
    result: JsonObject = {
        "eventId": event_id,
        "workspaceId": workspace_id,
        "dagRunId": dag_run_id,
        "seq": seq,
        "authorKind": "SYSTEM" if author_member_id is None else "MEMBER",
        "authorName": "SYSTEM" if author_member_id is None else "worker",
        "body": body,
        "createdAtMs": 20,
    }
    if author_member_id is not None:
        result["authorMemberId"] = author_member_id
    if author_epoch is not None:
        result["authorEpoch"] = author_epoch
    return result


def _run_payload(
    *,
    workspace_id: str = _WORKSPACE_ID,
    dag_run_id: str = _RUN_ID,
    title: str = "Event Run",
    revision: int = 1,
    created_at_ms: int = 10,
    updated_at_ms: int = 11,
) -> JsonObject:
    """Build one fresh source DAG run while omitting skipped nullable keys."""
    result: JsonObject = {
        "dagRunId": dag_run_id,
        "workspaceId": workspace_id,
        "title": title,
        "state": "ACTIVE",
        "executionPlan": "GRAPH",
        "staffingPolicy": "AUTO",
        "maxMembers": 4,
        "maxSpawnDepth": 2,
        "maxTotalTurns": 12,
        "totalTurnsUsed": 1,
        "requiredVerifierQuorum": 1,
        "baselineCommitOid": "a" * 40,
        "baselineTreeBlake3Hex": _DIGEST,
        "revision": revision,
        "createdAtMs": created_at_ms,
        "updatedAtMs": updated_at_ms,
        "replayed": False,
    }
    return result


def _post_event_response(
    *,
    event: JsonObject | None = None,
    replayed: bool = False,
    woken_member_ids: list[str] | None = None,
    coalesced_member_ids: list[str] | None = None,
) -> JsonObject:
    """Build one fresh source post-event response."""
    woken: list[JsonValue] = []
    coalesced: list[JsonValue] = []
    if woken_member_ids is not None:
        woken.extend(woken_member_ids)
    if coalesced_member_ids is not None:
        coalesced.extend(coalesced_member_ids)
    result: JsonObject = {
        "event": _event_payload() if event is None else event,
        "wokenMemberIds": woken,
        "coalescedWakeMemberIds": coalesced,
        "replayed": replayed,
    }
    return result


def _panel_payload(
    *,
    panel_id: str = _PANEL_ID,
    workspace_id: str = _WORKSPACE_ID,
    dag_run_id: str = _RUN_ID,
    required_quorum: int = 1,
    replayed: bool = False,
) -> JsonObject:
    """Build one fresh canonical source verification panel."""
    result: JsonObject = {
        "panelId": panel_id,
        "dagRunId": dag_run_id,
        "workspaceId": workspace_id,
        "requiredQuorum": required_quorum,
        "autoCreated": False,
        "seats": [],
        "createdAtMs": 20,
        "replayed": replayed,
    }
    return result


def _verdict_payload(
    *,
    verdict_id: str = "00000000-0000-0000-0000-000000000114",
    request_id: str = _REQUEST_ID,
    panel_id: str = _PANEL_ID,
    dag_run_id: str = _RUN_ID,
    verifier_member_id: str = _VERIFIER_ID,
    outcome: str = "ACCEPTED",
    reviewed_digest: str = _DIGEST,
    replayed: bool = False,
) -> JsonObject:
    """Build one fresh source canonical verdict record."""
    result: JsonObject = {
        "verdictId": verdict_id,
        "requestId": request_id,
        "panelId": panel_id,
        "dagRunId": dag_run_id,
        "verifierMemberId": verifier_member_id,
        "outcome": outcome,
        "reviewedDiffDigestHex": reviewed_digest,
        "rationale": "Reviewed the candidate.",
        "recordedAtMs": 20,
        "replayed": replayed,
    }
    return result


def _gate_payload() -> JsonObject:
    """Build one fresh verified convergence gate."""
    result: JsonObject = {
        "panelId": _PANEL_ID,
        "dagRunId": _RUN_ID,
        "convergedDiffDigestHex": _DIGEST,
        "requiredQuorum": 1,
        "acceptedVerdicts": [_verdict_payload()],
    }
    return result


def _convergence_payload(
    *,
    run: JsonObject | None = None,
    settled: bool = False,
    gate: JsonObject | None = None,
) -> JsonObject:
    """Build one fresh source convergence or settlement response."""
    result: JsonObject = {
        "run": _run_payload() if run is None else run,
        "settled": settled,
    }
    if gate is not None:
        result["gate"] = gate
    return result


def _page_payload(
    events: list[JsonValue],
    *,
    next_after_seq: int | None = None,
    has_more: bool = False,
) -> JsonObject:
    """Build a fresh source page with next cursor omitted when absent."""
    result: JsonObject = {"events": events, "hasMore": has_more}
    if next_after_seq is not None:
        result["nextAfterSeq"] = next_after_seq
    return result


def _client(
    method: str,
    path: str,
    status_code: int,
    payload: JsonValue,
    captured: list[httpx.Request],
) -> TestClient:
    """Build one Gateway client and capture its mocked upstream request."""
    routes: RouteResponseTable = {(method, path): (status_code, payload)}
    result = (
        GatewayTestClientBuilder().with_route_table(routes, on_match=captured.append).build_client()
    )
    return result


def _post_event_request(*, author_member_id: str | None = None) -> JsonObject:
    """Build a Gateway post request with required nullable optionals."""
    result: JsonObject = {
        "eventId": _EVENT_ID,
        "authorMemberId": author_member_id,
        "body": "Structured event update",
    }
    return result


def _panel_request() -> JsonObject:
    """Build a valid panel creation request."""
    result: JsonObject = {
        "requestId": _REQUEST_ID,
        "authorMemberIds": [_AUTHOR_ID],
        "verifierMemberIds": [_VERIFIER_ID],
        "requiredQuorum": 1,
    }
    return result


def _verdict_request(
    *,
    panel_id: str | None,
    outcome: str,
) -> JsonObject:
    """Build a valid verdict request with a required nullable panel ID."""
    result: JsonObject = {
        "requestId": _REQUEST_ID,
        "panelId": panel_id,
        "verifierMemberId": _VERIFIER_ID,
        "outcome": outcome,
        "reviewedDiffDigestHex": _DIGEST,
        "rationale": "Reviewed the candidate.",
    }
    return result


def _converge_request(
    *,
    target_state: str | None,
    stage_candidate_only: bool = False,
) -> JsonObject:
    """Build a convergence request with required nullable target state."""
    result: JsonObject = {
        "requestId": _REQUEST_ID,
        "convergedCommitOid": "a" * 40,
        "convergedTreeBlake3Hex": _DIGEST,
        "convergedDiffDigestHex": _DIGEST,
        "targetState": target_state,
        "stageCandidateOnly": stage_candidate_only,
    }
    return result


def _expect_source_body(request: httpx.Request) -> JsonValue:
    """Decode the exact mocked upstream request JSON body."""
    result = decode_json(request.content)
    return result


def test_post_event_preserves_optional_fields_and_replay_status() -> None:
    cases: dict[str, tuple[int, str | None, bool]] = {
        "created_without_optional_fields": (201, None, False),
        "replayed_with_explicit_author": (200, _AUTHOR_ID, True),
    }
    for case_id, (expected_status, author_member_id, replayed) in cases.items():
        event = _event_payload(
            author_member_id=author_member_id,
            author_epoch=1 if author_member_id is not None else None,
        )
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
            expected_status,
            _post_event_response(event=event, replayed=replayed),
            captured,
        )
        with client:
            response = client.post(
                f"{_BASE_PATH}/events",
                json=_post_event_request(author_member_id=author_member_id),
            )
        assert response.status_code == expected_status, (case_id, response.text)
        assert response.json()["replayed"] is replayed, case_id
        assert len(captured) == 1, case_id
        expected_body: JsonObject = {"eventId": _EVENT_ID, "body": "Structured event update"}
        if author_member_id is not None:
            expected_body["authorMemberId"] = author_member_id
        assert _expect_source_body(captured[0]) == expected_body, case_id


def test_post_event_rejects_source_correlation_and_replay_mismatches() -> None:
    cases: dict[str, tuple[int, JsonValue]] = {
        "wrong_event_id": (
            201,
            _post_event_response(event=_event_payload(event_id=_OTHER_EVENT_ID)),
        ),
        "foreign_workspace": (
            201,
            _post_event_response(event=_event_payload(workspace_id=_OTHER_EVENT_ID)),
        ),
        "foreign_run": (
            201,
            _post_event_response(event=_event_payload(dag_run_id=_OTHER_EVENT_ID)),
        ),
        "zero_seq": (
            201,
            _post_event_response(event=_event_payload(seq=0)),
        ),
        "wrong_author": (
            201,
            _post_event_response(
                event=_event_payload(author_member_id=_OTHER_VERIFIER_ID, author_epoch=1),
            ),
        ),
        "replay_status_mismatch": (
            201,
            _post_event_response(
                event=_event_payload(author_member_id=_AUTHOR_ID, author_epoch=1),
                replayed=True,
            ),
        ),
    }
    for case_id, (upstream_status, payload) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
            upstream_status,
            payload,
            captured,
        )
        with client:
            response = client.post(
                f"{_BASE_PATH}/events",
                json=_post_event_request(author_member_id=_AUTHOR_ID),
            )
        assert response.status_code == 502, (case_id, response.text)


def test_read_events_page_forwards_optional_query_and_normalizes_cursor() -> None:
    large_events: list[JsonValue] = [
        _event_payload(
            seq=sequence,
            event_id=f"00000000-0000-0000-0000-{sequence:012x}",
        )
        for sequence in range(1, 10)
    ]
    cases: dict[str, tuple[str, int, int, int | None, JsonValue]] = {
        "filtered_page": (
            "?afterSeq=4&limit=2",
            6,
            1,
            5,
            _page_payload(
                [_event_payload(seq=5, author_member_id=_AUTHOR_ID, author_epoch=2)],
                next_after_seq=5,
                has_more=True,
            ),
        ),
        "defaulted_page": (
            "",
            0,
            1,
            None,
            _page_payload([_event_payload(seq=1)]),
        ),
        "large_parallel_page": (
            "?limit=9",
            0,
            9,
            9,
            _page_payload(large_events, next_after_seq=9),
        ),
    }
    for case_id, (query, cursor, expected_count, next_seq, payload) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "GET",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
            200,
            payload,
            captured,
        )
        with client:
            response = client.get(f"{_BASE_PATH}/events{query}")
        assert response.status_code == 200, (case_id, response.text)
        assert len(response.json()["events"]) == expected_count, case_id
        assert len(captured) == 1, case_id
        if query:
            assert captured[0].url.query.decode() == query[1:], case_id
        else:
            assert captured[0].url.query == b"", case_id
        assert response.json().get("nextAfterSeq") == next_seq, case_id
        if case_id == "large_parallel_page":
            sequences = [event["seq"] for event in response.json()["events"]]
            assert sequences == list(range(1, 10)), (case_id, cursor)


def test_read_events_page_rejects_bad_order_scope_and_cursor() -> None:
    cases: dict[str, tuple[str, int, JsonValue]] = {
        "at_cursor": (
            "?afterSeq=5",
            200,
            _page_payload([_event_payload(seq=5)]),
        ),
        "foreign_workspace": (
            "",
            200,
            _page_payload([_event_payload(workspace_id=_OTHER_EVENT_ID)]),
        ),
        "foreign_run": (
            "",
            200,
            _page_payload([_event_payload(dag_run_id=_OTHER_EVENT_ID)]),
        ),
        "out_of_order": (
            "",
            200,
            _page_payload([_event_payload(seq=2), _event_payload(seq=1)]),
        ),
        "too_many": (
            "?limit=1",
            200,
            _page_payload([_event_payload(seq=1), _event_payload(seq=2)]),
        ),
        "numeric_boolean_sequence": (
            "",
            200,
            _page_payload([_event_payload(seq=True)]),
        ),
    }
    for case_id, (query, upstream_status, payload) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "GET",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
            upstream_status,
            payload,
            captured,
        )
        with client:
            response = client.get(f"{_BASE_PATH}/events{query}")
        assert response.status_code == 502, (case_id, response.text)


def test_read_events_page_rejects_duplicate_and_unknown_query_keys() -> None:
    queries = {
        "duplicate_cursor": "afterSeq=1&afterSeq=2",
        "unknown_key": "other=1",
    }
    for case_id, query in queries.items():
        captured: list[httpx.Request] = []
        client = _client(
            "GET",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
            200,
            _page_payload([]),
            captured,
        )
        with client:
            response = client.get(f"{_BASE_PATH}/events?{query}")
        assert response.status_code == 422, case_id
        assert not captured, case_id


def test_panel_create_preserves_replay_status_and_echoes() -> None:
    cases: dict[str, tuple[int, bool]] = {
        "created": (201, False),
        "replayed": (200, True),
    }
    for case_id, (expected_status, replayed) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/panels",
            expected_status,
            _panel_payload(replayed=replayed),
            captured,
        )
        with client:
            response = client.post(f"{_BASE_PATH}/panels", json=_panel_request())
        assert response.status_code == expected_status, (case_id, response.text)
        assert response.json()["replayed"] is replayed, case_id
        assert len(captured) == 1, case_id
        assert _expect_source_body(captured[0]) == {
            "requestId": _REQUEST_ID,
            "authorMemberIds": [_AUTHOR_ID],
            "verifierMemberIds": [_VERIFIER_ID],
            "requiredQuorum": 1,
        }, case_id


def test_panel_create_rejects_id_scope_quorum_and_status_mismatch() -> None:
    cases: dict[str, tuple[int, JsonValue]] = {
        "nil_panel_id": (201, _panel_payload(panel_id="00000000-0000-0000-0000-000000000000")),
        "foreign_workspace": (201, _panel_payload(workspace_id=_OTHER_EVENT_ID)),
        "foreign_run": (201, _panel_payload(dag_run_id=_OTHER_EVENT_ID)),
        "wrong_quorum": (201, _panel_payload(required_quorum=2)),
        "replayed_wrong_status": (201, _panel_payload(replayed=True)),
    }
    for case_id, (upstream_status, payload) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/panels",
            upstream_status,
            payload,
            captured,
        )
        with client:
            response = client.post(f"{_BASE_PATH}/panels", json=_panel_request())
        assert response.status_code == 502, (case_id, response.text)


def test_verdict_panel_omission_and_source_outcome_aliases() -> None:
    cases: dict[str, tuple[int, str | None, str, bool]] = {
        "new_without_panel_lowercase": (201, None, "accepted", False),
        "replayed_with_panel_camel_case": (200, _PANEL_ID, "needsChanges", True),
    }
    for case_id, (expected_status, panel_id, outcome, replayed) in cases.items():
        expected_panel = _PANEL_ID if panel_id is None else panel_id
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/verdicts",
            expected_status,
            _verdict_payload(
                panel_id=expected_panel,
                outcome="NEEDS_CHANGES" if replayed else "ACCEPTED",
                replayed=replayed,
            ),
            captured,
        )
        with client:
            response = client.post(
                f"{_BASE_PATH}/verdicts",
                json=_verdict_request(panel_id=panel_id, outcome=outcome),
            )
        assert response.status_code == expected_status, (case_id, response.text)
        assert response.json()["outcome"] == ("NEEDS_CHANGES" if replayed else "ACCEPTED"), case_id
        expected_body: JsonObject = {
            "requestId": _REQUEST_ID,
            "verifierMemberId": _VERIFIER_ID,
            "outcome": "NEEDS_CHANGES" if replayed else "ACCEPTED",
            "reviewedDiffDigestHex": _DIGEST,
            "rationale": "Reviewed the candidate.",
        }
        if panel_id is not None:
            expected_body["panelId"] = panel_id
        assert _expect_source_body(captured[0]) == expected_body, case_id


def test_verdict_rejects_response_echo_and_numeric_boolean_mismatches() -> None:
    numeric_boolean_verdict = _verdict_payload()
    numeric_boolean_verdict["recordedAtMs"] = True
    cases: dict[str, tuple[int, JsonValue]] = {
        "nil_verdict_id": (
            201,
            _verdict_payload(verdict_id="00000000-0000-0000-0000-000000000000"),
        ),
        "wrong_request_id": (201, _verdict_payload(request_id=_OTHER_REQUEST_ID)),
        "wrong_run_id": (201, _verdict_payload(dag_run_id=_OTHER_EVENT_ID)),
        "wrong_verifier": (201, _verdict_payload(verifier_member_id=_OTHER_VERIFIER_ID)),
        "nil_panel_id": (
            201,
            _verdict_payload(panel_id="00000000-0000-0000-0000-000000000000"),
        ),
        "wrong_requested_panel": (201, _verdict_payload(panel_id=_OTHER_PANEL_ID)),
        "wrong_replay_status": (201, _verdict_payload(replayed=True)),
        "numeric_boolean_time": (201, numeric_boolean_verdict),
    }
    for case_id, (upstream_status, payload) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/verdicts",
            upstream_status,
            payload,
            captured,
        )
        with client:
            response = client.post(
                f"{_BASE_PATH}/verdicts",
                json=_verdict_request(panel_id=_PANEL_ID, outcome="ACCEPTED"),
            )
        assert response.status_code == 502, (case_id, response.text)


def test_converge_omits_null_target_and_normalizes_source_alias() -> None:
    cases: dict[str, tuple[str | None, str]] = {
        "no_target": (None, "a" * 40),
        "source_camel_target": ("candidateReady", "a" * 40),
        "preserved_trimmed_uppercase_oid": (None, f" {'A' * 40} "),
    }
    for case_id, (target_state, commit_oid) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/converge",
            200,
            _convergence_payload(settled=False),
            captured,
        )
        request_body = _converge_request(target_state=target_state)
        request_body["convergedCommitOid"] = commit_oid
        with client:
            response = client.post(
                f"{_BASE_PATH}/converge",
                json=request_body,
            )
        assert response.status_code == 200, (case_id, response.text)
        assert response.json()["settled"] is False, case_id
        expected_body: JsonObject = {
            "requestId": _REQUEST_ID,
            "convergedCommitOid": commit_oid,
            "convergedTreeBlake3Hex": _DIGEST,
            "convergedDiffDigestHex": _DIGEST,
            "stageCandidateOnly": False,
        }
        if target_state is not None:
            expected_body["targetState"] = "CANDIDATE_READY"
        assert _expect_source_body(captured[0]) == expected_body, case_id


def test_converge_rejects_foreign_or_invalid_source_run() -> None:
    numeric_boolean_run = _convergence_payload()
    numeric_run = numeric_boolean_run["run"]
    assert isinstance(numeric_run, dict)
    numeric_run["replayed"] = 1
    cases: dict[str, tuple[JsonValue, JsonObject]] = {
        "foreign_run": (
            _convergence_payload(run=_run_payload(dag_run_id=_OTHER_EVENT_ID)),
            _converge_request(target_state=None),
        ),
        "invalid_run_update_time": (
            _convergence_payload(run=_run_payload(created_at_ms=20, updated_at_ms=19)),
            _converge_request(target_state=None),
        ),
        "numeric_boolean_run_flag": (
            numeric_boolean_run,
            _converge_request(target_state=None),
        ),
    }
    for case_id, (payload, request_body) in cases.items():
        captured: list[httpx.Request] = []
        client = _client(
            "POST",
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/converge",
            200,
            payload,
            captured,
        )
        with client:
            response = client.post(f"{_BASE_PATH}/converge", json=request_body)
        assert response.status_code == 502, (case_id, response.text)


def test_converge_rejects_source_invalid_stage_settled_combination() -> None:
    captured: list[httpx.Request] = []
    client = GatewayTestClientBuilder().build_client()
    with client:
        response = client.post(
            f"{_BASE_PATH}/converge",
            json=_converge_request(target_state="settled", stage_candidate_only=True),
        )
    assert response.status_code == 422
    assert not captured

    invalid_requests: dict[str, JsonObject] = {
        "zero_digest": _converge_request(target_state=None),
        "invalid_commit_oid": _converge_request(target_state=None),
    }
    invalid_requests["zero_digest"]["convergedDiffDigestHex"] = _ZERO_DIGEST
    invalid_requests["invalid_commit_oid"]["convergedCommitOid"] = "not-an-oid"
    for case_id, request_body in invalid_requests.items():
        client = GatewayTestClientBuilder().build_client()
        with client:
            invalid_response = client.post(f"{_BASE_PATH}/converge", json=request_body)
        assert invalid_response.status_code == 422, case_id


def test_settle_requires_settled_run_and_abort_sends_empty_json_body() -> None:
    cases: dict[str, tuple[str, int, JsonValue, JsonObject]] = {
        "settle": (
            "POST",
            200,
            _convergence_payload(settled=True, gate=_gate_payload()),
            dict(requestId=_REQUEST_ID),
        ),
        "abort": (
            "POST",
            200,
            _run_payload(),
            dict(),
        ),
    }
    for case_id, (method, expected_status, payload, request_body) in cases.items():
        leaf = "settle" if case_id == "settle" else "abort"
        captured: list[httpx.Request] = []
        client = _client(
            method,
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/{leaf}",
            expected_status,
            payload,
            captured,
        )
        with client:
            response = client.post(f"{_BASE_PATH}/{leaf}", json=request_body)
        assert response.status_code == expected_status, (case_id, response.text)
        assert len(captured) == 1, case_id
        assert _expect_source_body(captured[0]) == request_body, case_id
        if case_id == "settle":
            assert response.json()["settled"] is True

    captured = []
    client = _client(
        "POST",
        f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/settle",
        200,
        _convergence_payload(settled=False),
        captured,
    )
    with client:
        response = client.post(f"{_BASE_PATH}/settle", json={"requestId": _REQUEST_ID})
    assert response.status_code == 502


def test_abort_propagates_backend_errors_timeouts_and_foreign_run_rejection() -> None:
    abort_source = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/abort"
    error_cases: dict[str, tuple[int, JsonObject]] = {
        "not_found": (
            404,
            {"code": "DAG_RUN_NOT_FOUND", "message": "Run missing", "retryable": False},
        ),
        "conflict": (
            409,
            {
                "code": "DAG_RUN_ALREADY_SETTLED",
                "message": "Already settled",
                "retryable": False,
            },
        ),
    }
    for case_id, (upstream_status, body) in error_cases.items():
        captured: list[httpx.Request] = []
        client = _client("POST", abort_source, upstream_status, body, captured)
        with client:
            response = client.post(f"{_BASE_PATH}/abort", json={})
        assert response.status_code == upstream_status, (case_id, response.text)
        assert response.json() == body, case_id

    foreign_captured: list[httpx.Request] = []
    foreign_client = _client(
        "POST",
        abort_source,
        200,
        _run_payload(dag_run_id=_OTHER_EVENT_ID),
        foreign_captured,
    )
    with foreign_client:
        foreign_response = foreign_client.post(f"{_BASE_PATH}/abort", json={})
    assert foreign_response.status_code == 502
    assert foreign_response.json()["code"] == "orchestration_invalid_payload"

    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("upstream abort timeout", request=request)

    timeout_client = GatewayTestClientBuilder().with_handler(_timeout_handler).build_client()
    with timeout_client:
        timeout_response = timeout_client.post(f"{_BASE_PATH}/abort", json={})
    assert timeout_response.status_code == 504
    assert timeout_response.json()["code"] == "orchestration_timeout"
    assert timeout_response.json()["retryable"] is False


def test_event_routes_preserve_typed_domain_errors_and_document_transport_bounds() -> None:
    captured: list[httpx.Request] = []
    client = _client(
        "POST",
        f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/converge",
        409,
        {"code": "DAG_RUN_CONFLICT", "message": "conflict", "retryable": False},
        captured,
    )
    with client:
        response = client.post(
            f"{_BASE_PATH}/converge",
            json=_converge_request(target_state=None),
        )
    assert response.status_code == 409
    assert response.json() == {
        "code": "DAG_RUN_CONFLICT",
        "message": "conflict",
        "retryable": False,
    }

    captured = []
    client = _client(
        "GET",
        f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}/events",
        404,
        {"code": "NOT_FOUND", "message": "Event log missing", "retryable": False},
        captured,
    )
    with client:
        missing_response = client.get(f"{_BASE_PATH}/events")
    assert missing_response.status_code == 404
    assert missing_response.json() == {
        "code": "NOT_FOUND",
        "message": "Event log missing",
        "retryable": False,
    }

    client = GatewayTestClientBuilder().build_client()
    with client:
        schema_response = client.get("/openapi.json")
    assert schema_response.status_code == 200
    paths = schema_response.json()["paths"]
    operations = {
        ("post", f"{_BASE_TEMPLATE}/events"): {"200", "201"},
        ("get", f"{_BASE_TEMPLATE}/events"): {"200"},
        ("post", f"{_BASE_TEMPLATE}/panels"): {"200", "201"},
        ("post", f"{_BASE_TEMPLATE}/verdicts"): {"200", "201"},
        ("post", f"{_BASE_TEMPLATE}/converge"): {"200"},
        ("post", f"{_BASE_TEMPLATE}/settle"): {"200"},
        ("post", f"{_BASE_TEMPLATE}/abort"): {"200"},
    }
    for (method, path), success_statuses in operations.items():
        response_codes = set(paths[path][method]["responses"])
        assert success_statuses <= response_codes, (method, path, response_codes)
        assert {"404", "409", "413", "502", "504"} <= response_codes, (
            method,
            path,
            response_codes,
        )
