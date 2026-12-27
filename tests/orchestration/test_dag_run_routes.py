"""Builder-based regression coverage for Orchestration DAG-run contracts."""

import httpx
from fastapi.testclient import TestClient
from pydantic import JsonValue

from tests.shared.gateway_test_builder import (
    GatewayTestClientBuilder,
    RouteResponseTable,
)

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_DAG_RUN_ID = "00000000-0000-0000-0000-000000000002"
_MEMBER_ID = "00000000-0000-0000-0000-000000000004"
_PROFILE_ID = "00000000-0000-0000-0000-000000000005"
_PARTICIPANT_ID = "00000000-0000-0000-0000-000000000006"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_GATEWAY_DAG_RUN_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs"
_SOURCE_DAG_RUN_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs"


def run_payload(
    *,
    workspace_id: str = _WORKSPACE_ID,
    dag_run_id: str = _DAG_RUN_ID,
    replayed: bool = False,
    title: str = "Gateway contract run",
    state: str = "ACTIVE",
    execution_plan: str = "GRAPH",
    staffing_policy: str = "AUTO",
    created_at_ms: int = 100,
) -> JsonValue:
    """Build one source DAG-run response omitting Rust skip-serialized fields.

    Args:
        workspace_id: Source Workspace identity.
        dag_run_id: Source DAG-run identity.
        replayed: Whether the source response represents an exact replay.
        title: Source run title.
        state: Source DAG-run state.
        execution_plan: Source execution plan kind.
        staffing_policy: Source staffing policy kind.
        created_at_ms: Source creation and update time.
    Return:
        Source-shaped DAG-run JSON.
    """
    result: JsonValue = {
        "dagRunId": dag_run_id,
        "workspaceId": workspace_id,
        "title": title,
        "state": state,
        "executionPlan": execution_plan,
        "staffingPolicy": staffing_policy,
        "maxMembers": 8,
        "maxSpawnDepth": 3,
        "maxTotalTurns": 64,
        "totalTurnsUsed": 0,
        "requiredVerifierQuorum": 1,
        "baselineCommitOid": "0123456789abcdef0123456789abcdef01234567",
        "baselineTreeBlake3Hex": "b" * 64,
        "revision": 1,
        "createdAtMs": created_at_ms,
        "updatedAtMs": created_at_ms,
        "replayed": replayed,
    }
    return result


def member_payload(
    *,
    dag_run_id: str = _DAG_RUN_ID,
    workspace_id: str = _WORKSPACE_ID,
    member_state: str = "WAITING",
    roster_name: str = "worker-1",
    execution_preference: JsonValue | None = None,
    active_snapshot_id: JsonValue | None = None,
    include_active_snapshot_id: bool = False,
    latest_snapshot_id: JsonValue | None = None,
    latest_snapshot_attempt: JsonValue | None = None,
) -> JsonValue:
    """Build one source member response omitting Rust skip-serialized fields.

    Args:
        dag_run_id: Source DAG-run identity.
        workspace_id: Source Workspace identity.
        member_state: Source member state.
        roster_name: Source member roster name.
        execution_preference: Optional authoritative SQLite execution preference.
        active_snapshot_id: Optional active execution snapshot UUID value.
        include_active_snapshot_id: Whether to emit the activeSnapshotId key explicitly.
        latest_snapshot_id: Optional latest execution snapshot UUID value.
        latest_snapshot_attempt: Optional latest execution snapshot attempt value.
    Return:
        Source-shaped DAG-run member JSON.
    """
    member: dict[str, JsonValue] = {
        "memberId": _MEMBER_ID,
        "dagRunId": dag_run_id,
        "workspaceId": workspace_id,
        "rosterName": roster_name,
        "roleKind": "WORKER",
        "spawnDepth": 0,
        "workspaceMode": "INHERIT",
        "memberState": member_state,
        "identity": {
            "profileId": _PROFILE_ID,
            "participantId": _PARTICIPANT_ID,
            "principal": {"kind": "trusted_stdio", "id": ""},
        },
        "committedSeenSeq": 0,
        "inflightTargetSeq": 0,
        "queuedWakeSeq": 0,
        "attemptEpoch": 1,
        "turnsUsed": 0,
        "createdAtMs": 100,
        "updatedAtMs": 100,
    }
    if execution_preference is not None:
        member["executionPreference"] = execution_preference
    if include_active_snapshot_id or active_snapshot_id is not None:
        member["activeSnapshotId"] = active_snapshot_id
    if latest_snapshot_id is not None:
        member["latestSnapshotId"] = latest_snapshot_id
    if latest_snapshot_attempt is not None:
        member["latestSnapshotAttempt"] = latest_snapshot_attempt
    result: JsonValue = member
    return result


def request_with_field(payload: JsonValue, key: str, value: JsonValue) -> JsonValue:
    """Return one copied public request with a single field replaced.

    Args:
        payload: Base public request JSON object.
        key: Public camelCase field to replace.
        value: Replacement JSON value.
    Return:
        Updated public request JSON object.
    """
    if not isinstance(payload, dict):
        raise ValueError("Request fixture must be a JSON object")
    updated_payload = payload.copy()
    updated_payload[key] = value
    result: JsonValue = updated_payload
    return result


def make_client(
    method: str,
    path: str,
    status_code: int,
    payload: JsonValue,
    captured: list[httpx.Request],
) -> TestClient:
    """Build one isolated Orchestration source fixture client.

    Args:
        method: One source HTTP method.
        path: One exact source path.
        status_code: One source response status.
        payload: One source response body.
        captured: Requests recorded for the fixture.
    Return:
        Gateway TestClient with one isolated source fixture.
    """
    routes: RouteResponseTable = {(method, path): (status_code, payload)}
    client = (
        GatewayTestClientBuilder().with_route_table(routes, on_match=captured.append).build_client()
    )
    client.headers.update({"Authorization": "Bearer caller-token"})
    return client


def test_run_routes_reject_noncanonical_and_nil_path_ids_before_transport() -> None:
    uppercase_uuid = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
    nil_uuid = "00000000-0000-0000-0000-000000000000"
    cases: dict[str, tuple[str, str]] = {
        "uppercase_workspace": (
            _SOURCE_DAG_RUN_PATH,
            f"/orchestrations/workspaces/{uppercase_uuid}/dag-runs",
        ),
        "nil_workspace": (
            _SOURCE_DAG_RUN_PATH,
            f"/orchestrations/workspaces/{nil_uuid}/dag-runs",
        ),
        "uppercase_run": (
            f"{_SOURCE_DAG_RUN_PATH}/{_DAG_RUN_ID}",
            f"{_GATEWAY_DAG_RUN_PATH}/{uppercase_uuid}",
        ),
    }
    for case_id, (source_path, gateway_path) in cases.items():
        captured: list[httpx.Request] = []
        client = make_client("GET", source_path, 200, {}, captured)
        with client:
            response = client.get(gateway_path)

        assert response.status_code == 422, (case_id, response.text)
        assert captured == [], case_id


def test_list_runs_checks_requested_count_and_run_readback_contracts() -> None:
    second_run_id = "00000000-0000-0000-0000-000000000008"
    cases: dict[str, tuple[list[JsonValue], int, int]] = {
        "valid_ordered_list": (
            [run_payload(), run_payload(dag_run_id=second_run_id)],
            2,
            200,
        ),
        "over_requested_count": (
            [run_payload(), run_payload(dag_run_id=second_run_id)],
            1,
            502,
        ),
        "empty_title": ([run_payload(title="")], 1, 502),
        "whitespace_title": ([run_payload(title=" ")], 1, 200),
        "negative_creation_time": ([run_payload(created_at_ms=-1)], 1, 502),
        "update_before_creation": (
            [{**run_payload(created_at_ms=101), "updatedAtMs": 100}],
            1,
            502,
        ),
        "unknown_run_state": ([run_payload(state="UNKNOWN")], 1, 502),
    }
    for case_id, (runs, requested_limit, expected_status) in cases.items():
        captured: list[httpx.Request] = []
        client = make_client("GET", _SOURCE_DAG_RUN_PATH, 200, {"runs": runs}, captured)
        with client:
            response = client.get(_GATEWAY_DAG_RUN_PATH, params={"limit": requested_limit})

        assert response.status_code == expected_status, (case_id, response.text)
        assert len(captured) == 1, case_id
        assert captured[0].url.params["limit"] == str(requested_limit), case_id
        if case_id == "valid_ordered_list":
            assert [run["dagRunId"] for run in response.json()["runs"]] == [
                _DAG_RUN_ID,
                second_run_id,
            ]
        if case_id == "whitespace_title":
            assert response.json()["runs"][0]["title"] == " ", case_id


def test_inspection_normalizes_optional_fields_and_checks_path_identity() -> None:
    source_path = f"{_SOURCE_DAG_RUN_PATH}/{_DAG_RUN_ID}"
    gateway_path = f"{_GATEWAY_DAG_RUN_PATH}/{_DAG_RUN_ID}"
    source_payload: dict[str, JsonValue] = {
        "run": run_payload(),
        "members": [member_payload()],
        "verdicts": [],
        "acceptanceCriteria": [],
    }
    verdict: dict[str, JsonValue] = {
        "verdictId": _REQUEST_ID,
        "requestId": _REQUEST_ID,
        "panelId": _PARTICIPANT_ID,
        "dagRunId": _DAG_RUN_ID,
        "verifierMemberId": _MEMBER_ID,
        "outcome": "ACCEPTED",
        "reviewedDiffDigestHex": "1" * 64,
        "rationale": "Reviewed the candidate.",
        "recordedAtMs": 20,
        "replayed": False,
    }
    panel: dict[str, JsonValue] = {
        "panelId": _PARTICIPANT_ID,
        "dagRunId": _DAG_RUN_ID,
        "workspaceId": _WORKSPACE_ID,
        "requiredQuorum": 1,
        "autoCreated": False,
        "seats": [],
        "createdAtMs": 20,
        "replayed": False,
    }
    evaluated_criteria: list[JsonValue] = [
        {
            "id": "tests-pass",
            "text": "All workspace tests pass",
            "status": "MET",
            "evidence": "cargo test: 412 passed",
        },
        {
            "id": "docs",
            "text": "README documents the flag",
            "status": "UNOBSERVED",
            "evidence": None,
        },
    ]
    cases: dict[str, tuple[JsonValue, int]] = {
        "valid_snapshot": (source_payload, 200),
        "enriched_driver_snapshot": (
            {
                "run": run_payload(state="SETTLED"),
                "members": [member_payload()],
                "verdicts": [],
                "acceptanceCriteria": [],
                "driverStatus": "IDLE",
                "terminalDisposition": "DELIVERED",
                "terminalSummary": "Reassembled coordinator terminal synthesis.",
                "settlementQuality": "DEGRADED_PARTIAL_ROSTER",
                "settlementQualityReason": "REVIEW_INCOMPLETE",
            },
            200,
        ),
        "unknown_settlement_quality_reason": (
            {
                "run": run_payload(state="SETTLED"),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [],
                "settlementQualityReason": "NOT_A_REASON",
            },
            502,
        ),
        "overlong_terminal_summary": (
            {
                "run": run_payload(state="SETTLED"),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [],
                "driverStatus": "IDLE",
                "terminalDisposition": "DELIVERED",
                "terminalSummary": "s" * 32_769,
            },
            502,
        ),
        "invalid_driver_status": (
            {
                "run": run_payload(),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [],
                "driverStatus": "NOT_A_STATUS",
            },
            502,
        ),
        "foreign_run": (
            {
                "run": run_payload(workspace_id="00000000-0000-0000-0000-000000000009"),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [],
            },
            502,
        ),
        "empty_roster_name": (
            {**source_payload, "members": [member_payload(roster_name="")]},
            502,
        ),
        "foreign_verdict": (
            {**source_payload, "verdicts": [{**verdict, "dagRunId": _PROFILE_ID}]},
            502,
        ),
        "numeric_boolean_verdict_time": (
            {**source_payload, "verdicts": [{**verdict, "recordedAtMs": True}]},
            502,
        ),
        "valid_panel_and_verdict": (
            {**source_payload, "verdicts": [verdict], "verificationPanel": panel},
            200,
        ),
        "foreign_panel": (
            {**source_payload, "verificationPanel": {**panel, "workspaceId": _PROFILE_ID}},
            502,
        ),
        "evaluated_acceptance_criteria": (
            {
                "run": run_payload(state="SETTLED"),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": evaluated_criteria,
            },
            200,
        ),
        "missing_acceptance_criteria": (
            {"run": run_payload(), "members": [], "verdicts": []},
            502,
        ),
        "unknown_criterion_status": (
            {
                "run": run_payload(),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [
                    {
                        "id": "tests-pass",
                        "text": "Tests pass",
                        "status": "PARTIAL",
                        "evidence": None,
                    }
                ],
            },
            502,
        ),
        "criterion_missing_evidence_key": (
            {
                "run": run_payload(),
                "members": [],
                "verdicts": [],
                "acceptanceCriteria": [{"id": "tests-pass", "text": "Tests pass", "status": "MET"}],
            },
            502,
        ),
    }
    for case_id, (payload, expected_status) in cases.items():
        captured: list[httpx.Request] = []
        client = make_client("GET", source_path, 200, payload, captured)
        with client:
            response = client.get(gateway_path)

        assert response.status_code == expected_status, (case_id, response.text)
        assert len(captured) == 1, case_id
        if case_id == "valid_snapshot":
            assert response.json()["verificationPanel"] is None, case_id
            assert response.json()["driverStatus"] is None, case_id
            assert response.json()["terminalDisposition"] is None, case_id
            assert response.json()["terminalSummary"] is None, case_id
            assert response.json()["acceptanceCriteria"] == [], case_id
            assert response.json()["members"][0]["activeSnapshotId"] is None, case_id
            assert response.json()["members"][0]["latestSnapshotId"] is None, case_id
            assert response.json()["members"][0]["latestSnapshotAttempt"] is None, case_id
            assert response.json()["members"][0]["executionPreference"] is None, case_id
        if case_id == "enriched_driver_snapshot":
            assert response.json()["driverStatus"] == "IDLE", case_id
            assert response.json()["terminalDisposition"] == "DELIVERED", case_id
            assert (
                response.json()["terminalSummary"] == "Reassembled coordinator terminal synthesis."
            ), case_id
            assert response.json()["settlementQualityReason"] == "REVIEW_INCOMPLETE", case_id
        if case_id == "valid_panel_and_verdict":
            assert response.json()["verdicts"] == [verdict], case_id
            assert response.json()["verificationPanel"] == panel, case_id
        if case_id == "evaluated_acceptance_criteria":
            assert response.json()["acceptanceCriteria"] == evaluated_criteria, case_id


def test_dag_run_member_execution_preference_passthrough_and_fail_closed() -> None:
    preference: JsonValue = {
        "cliEngine": "agy",
        "preferredModel": "gemini-4-carbon",
        "preferredReasoning": "medium",
        "capabilities": ["planning", "review"],
        "rolePromptDigestHex": None,
    }
    inspect_source = f"{_SOURCE_DAG_RUN_PATH}/{_DAG_RUN_ID}"
    inspect_gateway = f"{_GATEWAY_DAG_RUN_PATH}/{_DAG_RUN_ID}"

    inspect_payload: dict[str, JsonValue] = {
        "run": run_payload(),
        "members": [member_payload(execution_preference=preference)],
        "verdicts": [],
        "acceptanceCriteria": [],
    }
    captured: list[httpx.Request] = []
    with make_client("GET", inspect_source, 200, inspect_payload, captured) as client:
        inspect_response = client.get(inspect_gateway)
    assert inspect_response.status_code == 200, inspect_response.text
    assert inspect_response.json()["members"][0]["executionPreference"] == preference

    invalid_preferences: dict[str, JsonValue] = {
        "unknown_cli_engine": {
            "cliEngine": "unknown",
            "preferredModel": "gemini-4-carbon",
            "preferredReasoning": "medium",
            "capabilities": [],
            "rolePromptDigestHex": None,
        },
        "empty_preferred_model": {
            "cliEngine": "agy",
            "preferredModel": "",
            "preferredReasoning": "medium",
            "capabilities": [],
            "rolePromptDigestHex": None,
        },
        "unknown_extra_field": {
            "cliEngine": "agy",
            "preferredModel": "gemini-4-carbon",
            "preferredReasoning": "medium",
            "capabilities": [],
            "rolePromptDigestHex": None,
            "extraKey": True,
        },
    }
    for case_id, bad_preference in invalid_preferences.items():
        bad_payload: JsonValue = {
            **inspect_payload,
            "members": [member_payload(execution_preference=bad_preference)],
        }
        bad_captured: list[httpx.Request] = []
        with make_client("GET", inspect_source, 200, bad_payload, bad_captured) as bad_client:
            bad_response = bad_client.get(inspect_gateway)
        assert bad_response.status_code == 502, (case_id, bad_response.text)
        assert bad_response.json()["code"] == "orchestration_invalid_payload", case_id


def test_dag_run_member_latest_snapshot_passthrough_and_fail_closed() -> None:
    latest_snapshot_id = "11111111-2222-4333-8444-555555555555"
    inspect_source = f"{_SOURCE_DAG_RUN_PATH}/{_DAG_RUN_ID}"
    inspect_gateway = f"{_GATEWAY_DAG_RUN_PATH}/{_DAG_RUN_ID}"

    killed_member = member_payload(
        member_state="KILLED",
        active_snapshot_id=None,
        include_active_snapshot_id=True,
        latest_snapshot_id=latest_snapshot_id,
        latest_snapshot_attempt=1,
    )
    inspect_payload: JsonValue = {
        "run": run_payload(state="ABORTED"),
        "members": [killed_member],
        "verdicts": [],
        "acceptanceCriteria": [],
    }
    captured: list[httpx.Request] = []
    with make_client("GET", inspect_source, 200, inspect_payload, captured) as client:
        inspect_response = client.get(inspect_gateway)

    assert inspect_response.status_code == 200, inspect_response.text
    inspected_member = inspect_response.json()["members"][0]
    assert inspected_member["activeSnapshotId"] is None
    assert inspected_member["latestSnapshotId"] == latest_snapshot_id
    assert inspected_member["latestSnapshotAttempt"] == 1

    invalid_cases: dict[str, JsonValue] = {
        "zero_attempt": member_payload(
            member_state="KILLED",
            latest_snapshot_id=latest_snapshot_id,
            latest_snapshot_attempt=0,
        ),
        "negative_attempt": member_payload(
            member_state="KILLED",
            latest_snapshot_id=latest_snapshot_id,
            latest_snapshot_attempt=-1,
        ),
        "bool_attempt": member_payload(
            member_state="KILLED",
            latest_snapshot_id=latest_snapshot_id,
            latest_snapshot_attempt=True,
        ),
        "string_attempt": member_payload(
            member_state="KILLED",
            latest_snapshot_id=latest_snapshot_id,
            latest_snapshot_attempt="1",
        ),
        "invalid_snapshot_uuid": member_payload(
            member_state="KILLED",
            latest_snapshot_id="not-a-uuid",
            latest_snapshot_attempt=1,
        ),
    }
    for case_id, bad_member in invalid_cases.items():
        bad_payload: JsonValue = {
            "run": run_payload(state="ABORTED"),
            "members": [bad_member],
            "verdicts": [],
            "acceptanceCriteria": [],
        }
        bad_captured: list[httpx.Request] = []
        bad_client = make_client("GET", inspect_source, 200, bad_payload, bad_captured)
        with bad_client:
            bad_response = bad_client.get(inspect_gateway)
        assert bad_response.status_code == 502, (case_id, bad_response.text)
        assert bad_response.json()["code"] == "orchestration_invalid_payload", case_id
