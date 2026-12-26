"""Contract tests for Orchestration Autonomy routes and source outcomes."""

from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue, TypeAdapter, ValidationError

from app.orchestration.schema.execution.orchestration_execution_schema import (
    PurgeExecutionSnapshotsRequest,
)
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_WORKSPACE_ID = "00000000-0000-7000-8000-000000000001"
_GOAL_ID = "00000000-0000-7000-8000-000000000002"
_NODE_ID = "00000000-0000-7000-8000-000000000003"
_ASSIGNMENT_ID = "00000000-0000-7000-8000-000000000004"
_PROFILE_ID = "00000000-0000-7000-8000-000000000005"
_REQUEST_ID = "00000000-0000-7000-8000-000000000010"


def _build_client(
    routes: RouteResponseTable,
    *,
    on_match: Callable[[httpx.Request], None] | None,
) -> TestClient:
    return (
        GatewayTestClientBuilder()
        .with_route_table(routes, on_match=on_match)
        .with_bearer_auth("caller-token")
        .build_client()
    )


def test_scope_list_returns_source_root_array() -> None:
    routes: RouteResponseTable = {
        ("GET", "/internal/v1/workspaces/scopes"): (
            200,
            [
                {
                    "workspaceId": _WORKSPACE_ID,
                    "locationId": "00000000-0000-7000-8000-000000000011",
                    "locationRevision": 1,
                    "workspaceRevision": 3,
                    "locator": "v1:location:1:workspace",
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1700,
                    "replayed": False,
                },
            ],
        ),
    }
    client = _build_client(routes, on_match=None)

    with client:
        response = client.get(
            "/orchestrations/workspaces/scopes",
            headers={"Authorization": "Bearer caller-token"},
        )

    assert response.status_code == 200
    assert isinstance(response.json(), list)
    assert response.json()[0]["workspaceId"] == _WORKSPACE_ID


def test_scope_list_rejects_duplicate_inactive_and_over_limit_projections() -> None:
    source_path = "/internal/v1/workspaces/scopes"
    active_scope = {
        "workspaceId": _WORKSPACE_ID,
        "locationId": "00000000-0000-7000-8000-000000000011",
        "locationRevision": 1,
        "workspaceRevision": 3,
        "locator": "v1:location:1:workspace",
        "active": True,
        "revision": 1,
        "generation": 1,
        "updatedAtMs": 1700,
        "replayed": False,
    }
    cases: dict[str, list[JsonValue]] = {
        "duplicate workspace": [active_scope, active_scope],
        "inactive record": [{**active_scope, "active": False}],
        "over source bound": [
            {
                **active_scope,
                "workspaceId": f"00000000-0000-7000-8000-{index:012x}",
            }
            for index in range(1, 66)
        ],
    }

    for payload in cases.values():
        client = _build_client({("GET", source_path): (200, payload)}, on_match=None)
        with client:
            response = client.get("/orchestrations/workspaces/scopes")
        assert response.status_code == 502
        assert response.json()["code"] == "orchestration_invalid_payload"


def test_scope_registration_returns_matching_source_scope() -> None:
    location_id = "00000000-0000-7000-8000-000000000011"
    source_path = "/internal/v1/workspaces/scopes"
    source_scope = {
        "workspaceId": _WORKSPACE_ID,
        "locationId": location_id,
        "locationRevision": 1,
        "workspaceRevision": 3,
        "locator": "v1:location:1:workspace",
    }
    source_result = {
        **source_scope,
        "active": True,
        "revision": 1,
        "generation": 1,
        "updatedAtMs": 1700,
        "replayed": False,
    }
    routes: RouteResponseTable = {("POST", source_path): (200, source_result)}
    client = _build_client(routes, on_match=None)

    with client:
        response = client.post(
            "/orchestrations/workspaces/scopes",
            json={
                "requestId": _REQUEST_ID,
                "expectedRevision": 0,
                "scope": source_scope,
            },
        )

    assert response.status_code == 200
    assert response.json() == source_result


def test_scope_registration_rejects_nonadvancing_source_revision() -> None:
    location_id = "00000000-0000-7000-8000-000000000011"
    source_path = "/internal/v1/workspaces/scopes"
    source_result = {
        "workspaceId": _WORKSPACE_ID,
        "locationId": location_id,
        "locationRevision": 1,
        "workspaceRevision": 3,
        "locator": "v1:location:1:workspace",
        "active": True,
        "revision": 0,
        "generation": 0,
        "updatedAtMs": 1700,
        "replayed": False,
    }
    client = _build_client({("POST", source_path): (200, source_result)}, on_match=None)

    with client:
        response = client.post(
            "/orchestrations/workspaces/scopes",
            json={
                "requestId": _REQUEST_ID,
                "expectedRevision": 0,
                "scope": {
                    "workspaceId": _WORKSPACE_ID,
                    "locationId": location_id,
                    "locationRevision": 1,
                    "workspaceRevision": 3,
                    "locator": "v1:location:1:workspace",
                },
            },
        )

    assert response.status_code == 502
    assert response.json()["code"] == "orchestration_invalid_payload"


def test_missing_scope_query_normalizes_source_omission_to_null() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/scopes"
    routes: RouteResponseTable = {
        ("GET", source_path): (200, {"workspaceId": _WORKSPACE_ID}),
    }
    client = _build_client(routes, on_match=None)

    with client:
        response = client.get(f"/orchestrations/workspaces/{_WORKSPACE_ID}/scopes")

    assert response.status_code == 200
    assert response.json() == {"workspaceId": _WORKSPACE_ID, "scope": None}


def test_scope_query_rejects_workspace_id_outside_the_route_path() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/scopes"
    routes: RouteResponseTable = {
        ("GET", source_path): (
            200,
            {"workspaceId": "00000000-0000-7000-8000-000000000021"},
        ),
    }
    client = _build_client(routes, on_match=None)

    with client:
        response = client.get(f"/orchestrations/workspaces/{_WORKSPACE_ID}/scopes")

    assert response.status_code == 502
    assert response.json()["code"] == "orchestration_invalid_payload"


def test_snapshot_query_uses_exact_camel_case_key_and_normalizes_missing_record() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    recorded_queries: list[dict[str, str]] = []
    routes: RouteResponseTable = {
        ("GET", source_path): (
            200,
            {
                "workspaceId": _WORKSPACE_ID,
                "goalId": _GOAL_ID,
                "dagRevision": 2,
                "nodeId": _NODE_ID,
                "assignmentId": _ASSIGNMENT_ID,
                "attempt": 0,
            },
        ),
    }

    def record_query(request: httpx.Request) -> None:
        recorded_queries.append(dict(request.url.params))

    client = _build_client(routes, on_match=record_query)
    params = {
        "goalId": _GOAL_ID,
        "dagRevision": "2",
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": "0",
    }

    with client:
        response = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots",
            params=params,
        )

    assert response.status_code == 200
    assert response.json()["record"] is None
    assert recorded_queries == [params]


def test_snapshot_readback_validates_exact_attempt_and_record_fields() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    params = {
        "goalId": _GOAL_ID,
        "dagRevision": "2",
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": "0",
    }
    record: dict[str, JsonValue] = {
        "snapshotId": "00000000-0000-7000-8000-000000000020",
        "workspaceId": _WORKSPACE_ID,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "state": {
            "status": "UNKNOWN",
            "ownership": {
                "pid": 123,
                "pgid": 123,
                "startTime": "1700",
                "bootId": "boot-1",
            },
            "exitCode": None,
            "unknownReason": "EXECUTION_TIMED_OUT",
            "observedAtMs": 2100,
        },
        "revision": 2,
        "updatedAtMs": 2100,
    }
    source_result: dict[str, JsonValue] = {
        "workspaceId": _WORKSPACE_ID,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "record": record,
    }
    cases: dict[str, tuple[dict[str, JsonValue], int]] = {
        "valid_unknown_record": (source_result, 200),
        "explicit_null_record": ({**source_result, "record": None}, 200),
        "maximum_record_revision": (
            {**source_result, "record": {**record, "revision": 2**64 - 1}},
            200,
        ),
    }
    mismatched_fields: dict[str, JsonValue] = {
        "workspaceId": _PROFILE_ID,
        "goalId": _PROFILE_ID,
        "dagRevision": 3,
        "nodeId": _PROFILE_ID,
        "assignmentId": _PROFILE_ID,
        "attempt": 1,
    }
    for field, value in mismatched_fields.items():
        cases[f"outer_{field}"] = ({**source_result, field: value}, 502)
        cases[f"record_{field}"] = (
            {**source_result, "record": {**record, field: value}},
            502,
        )
    invalid_records: dict[str, tuple[str, JsonValue]] = {
        "nil_snapshot": ("snapshotId", "00000000-0000-0000-0000-000000000000"),
        "zero_revision": ("revision", 0),
        "negative_revision": ("revision", -1),
        "overflow_revision": ("revision", 2**64),
        "boolean_revision": ("revision", True),
        "text_revision": ("revision", "2"),
    }
    for name, (field, value) in invalid_records.items():
        cases[name] = ({**source_result, "record": {**record, field: value}}, 502)
    invalid_query_values: dict[str, JsonValue] = {
        "boolean": True,
        "float": 2.0,
        "text": "2",
    }
    for name, value in invalid_query_values.items():
        cases[f"dag_revision_{name}"] = ({**source_result, "dagRevision": value}, 502)
        attempt_value = {"boolean": False, "float": 0.0, "text": "0"}[name]
        cases[f"attempt_{name}"] = ({**source_result, "attempt": attempt_value}, 502)

    for name, (payload, expected_status) in cases.items():
        routes: RouteResponseTable = {("GET", source_path): (200, payload)}
        with _build_client(routes, on_match=None) as client:
            response = client.get(
                f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots",
                params=params,
            )
        assert response.status_code == expected_status, name
        if expected_status == 200:
            assert response.json() == payload, name
        else:
            assert response.json()["code"] == "orchestration_invalid_payload", name
            assert response.json()["workspace_id"] == _WORKSPACE_ID, name

    with _build_client({}, on_match=None) as client:
        for name in ("nil_snapshot", "zero_revision"):
            payload = cases[name][0]
            diagnostic = client.post(
                "/diagnostics/contracts/orchestration.execution_snapshot_get/validate",
                json={"value": payload},
            )
            assert diagnostic.status_code == 200
            assert diagnostic.json()["valid"] is False, name


def test_snapshot_query_rejects_missing_duplicate_and_unknown_keys() -> None:
    path = f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    complete_params = [
        ("goalId", _GOAL_ID),
        ("dagRevision", "2"),
        ("nodeId", _NODE_ID),
        ("assignmentId", _ASSIGNMENT_ID),
        ("attempt", "0"),
    ]
    cases: dict[str, list[tuple[str, str]]] = {
        "missing attempt": complete_params[:-1],
        "duplicate attempt": [*complete_params, ("attempt", "1")],
        "unknown key": [*complete_params, ("unexpected", "value")],
    }

    for params in cases.values():
        client = _build_client({}, on_match=None)
        with client:
            response = client.get(path, params=params)
        assert response.status_code == 422


def test_snapshot_validation_conflict_preserves_typed_source_body() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    rejection = {
        "committed": False,
        "rejectionCode": "ENGINE_MISMATCH",
        "detail": "Resolved engine does not match profile.",
        "record": None,
    }
    routes: RouteResponseTable = {("POST", source_path): (409, rejection)}
    client = _build_client(routes, on_match=None)
    request_body = {
        "requestId": _REQUEST_ID,
        "snapshotId": "00000000-0000-7000-8000-000000000012",
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "activityId": "00000000-0000-7000-8000-000000000013",
        "profileId": _PROFILE_ID,
        "profileRevision": 1,
        "resolvedEngine": "codex",
        "resolvedModel": "gpt-6-astra",
        "resolvedReasoning": None,
        "rolePromptDigestHex": None,
        "worktreePath": "/workspaces/autonomy/worker-1",
        "leaseId": "00000000-0000-7000-8000-000000000014",
        "leaseRevision": 1,
        "leaseExpiresAtMs": 90000,
        "mcpGrant": None,
        "permissions": {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        },
        "timeouts": {
            "startupTimeoutMs": 5000,
            "executionTimeoutMs": 60000,
            "terminationGraceMs": 5000,
        },
    }

    with client:
        response = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots",
            json=request_body,
        )

    assert response.status_code == 409
    assert response.json() == rejection


def test_snapshot_prepare_returns_committed_record() -> None:
    workspace_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}"
    snapshot_id = "00000000-0000-7000-8000-000000000012"
    activity_id = "00000000-0000-7000-8000-000000000013"
    lease_id = "00000000-0000-7000-8000-000000000014"
    source_result = {
        "committed": True,
        "rejectionCode": None,
        "detail": None,
        "record": {
            "snapshotId": snapshot_id,
            "workspaceId": _WORKSPACE_ID,
            "goalId": _GOAL_ID,
            "dagRevision": 2,
            "nodeId": _NODE_ID,
            "assignmentId": _ASSIGNMENT_ID,
            "attempt": 0,
            "state": {
                "status": "PREPARED",
                "ownership": None,
                "exitCode": None,
                "unknownReason": None,
                "observedAtMs": None,
            },
            "revision": 1,
            "updatedAtMs": 1900,
        },
    }
    routes: RouteResponseTable = {
        ("POST", f"{workspace_path}/execution-snapshots"): (200, source_result),
    }
    client = _build_client(routes, on_match=None)
    request_body = {
        "requestId": _REQUEST_ID,
        "snapshotId": snapshot_id,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "activityId": activity_id,
        "profileId": _PROFILE_ID,
        "profileRevision": 1,
        "resolvedEngine": "codex",
        "resolvedModel": "gpt-6-astra",
        "resolvedReasoning": None,
        "rolePromptDigestHex": None,
        "worktreePath": "/workspaces/autonomy/worker-1",
        "leaseId": lease_id,
        "leaseRevision": 1,
        "leaseExpiresAtMs": 90000,
        "mcpGrant": {
            "tokenId": "00000000-0000-7000-8000-000000000017",
            "issuedAtMs": 100,
            "expiresAtMs": 90000,
        },
        "permissions": {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        },
        "timeouts": {
            "startupTimeoutMs": 5000,
            "executionTimeoutMs": 60000,
            "terminationGraceMs": 5000,
        },
    }

    with client:
        response = client.post(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots",
            json=request_body,
        )

    assert response.status_code == 200
    assert response.json() == source_result


def test_snapshot_prepare_rejects_invalid_status_and_result_pairs() -> None:
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    snapshot_id = "00000000-0000-7000-8000-000000000012"
    record = {
        "snapshotId": snapshot_id,
        "workspaceId": _WORKSPACE_ID,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "state": {
            "status": "PREPARED",
            "ownership": None,
            "exitCode": None,
            "unknownReason": None,
            "observedAtMs": None,
        },
        "revision": 1,
        "updatedAtMs": 1900,
    }
    committed = {
        "committed": True,
        "rejectionCode": None,
        "detail": None,
        "record": record,
    }
    rejected = {
        "committed": False,
        "rejectionCode": "ENGINE_MISMATCH",
        "detail": "Resolved engine does not match profile.",
        "record": None,
    }
    malformed_rejection = {
        "committed": False,
        "rejectionCode": None,
        "detail": "Missing rejection code.",
        "record": None,
    }
    missing_commit_record = {
        "committed": True,
        "rejectionCode": None,
        "detail": None,
        "record": None,
    }
    cases: dict[str, tuple[int, JsonValue]] = {
        "rejection on HTTP 200": (200, rejected),
        "commit on HTTP 409": (409, committed),
        "commit without record": (200, missing_commit_record),
        "rejection without code": (409, malformed_rejection),
    }
    mismatched_record_fields: dict[str, JsonValue] = {
        "snapshotId": _PROFILE_ID,
        "workspaceId": _PROFILE_ID,
        "goalId": _PROFILE_ID,
        "dagRevision": 3,
        "nodeId": _PROFILE_ID,
        "assignmentId": _PROFILE_ID,
        "attempt": 1,
    }
    for field, value in mismatched_record_fields.items():
        cases[f"mismatched_record_{field}"] = (
            200,
            {**committed, "record": {**record, field: value}},
        )
    request_body = {
        "requestId": _REQUEST_ID,
        "snapshotId": snapshot_id,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "activityId": "00000000-0000-7000-8000-000000000013",
        "profileId": _PROFILE_ID,
        "profileRevision": 1,
        "resolvedEngine": "codex",
        "resolvedModel": "gpt-6-astra",
        "resolvedReasoning": None,
        "rolePromptDigestHex": None,
        "worktreePath": "/workspaces/autonomy/worker-1",
        "leaseId": "00000000-0000-7000-8000-000000000014",
        "leaseRevision": 1,
        "leaseExpiresAtMs": 90000,
        "mcpGrant": None,
        "permissions": {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        },
        "timeouts": {
            "startupTimeoutMs": 5000,
            "executionTimeoutMs": 60000,
            "terminationGraceMs": 5000,
        },
    }

    for response_case in cases.values():
        status_code, source_payload = response_case
        client = _build_client(
            {("POST", source_path): (status_code, source_payload)}, on_match=None
        )
        with client:
            response = client.post(
                f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots",
                json=request_body,
            )
        assert response.status_code == 502
        assert response.json()["code"] == "orchestration_invalid_payload"


def test_malformed_scope_result_is_rejected_as_invalid_upstream_payload() -> None:
    routes: RouteResponseTable = {
        ("GET", "/internal/v1/workspaces/scopes"): (
            200,
            [{"workspaceId": "not-a-uuid"}],
        ),
    }
    client = _build_client(routes, on_match=None)

    with client:
        response = client.get("/orchestrations/workspaces/scopes")

    assert response.status_code == 502
    assert response.json()["code"] == "orchestration_invalid_payload"


def test_snapshot_purge_forwards_by_ids_dag_run_and_combined_payloads() -> None:
    """Forward strict snapshot-purge variants and validate source purge receipts."""
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots/purge"
    public_path = f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots/purge"
    snapshot_a = "00000000-0000-7000-8000-000000000021"
    snapshot_b = "00000000-0000-7000-8000-000000000022"
    dag_run_id = "00000000-0000-7000-8000-000000000023"

    valid_cases: dict[str, tuple[dict[str, JsonValue], dict[str, JsonValue], int]] = {
        "snapshot_ids_only": (
            {"snapshotIds": [snapshot_a, snapshot_b]},
            {"snapshotIds": [snapshot_a, snapshot_b], "dagRunId": None},
            2,
        ),
        "dag_run_only": (
            {"dagRunId": dag_run_id},
            {"snapshotIds": [], "dagRunId": dag_run_id},
            4,
        ),
        "combined": (
            {"snapshotIds": [snapshot_a], "dagRunId": dag_run_id},
            {"snapshotIds": [snapshot_a], "dagRunId": dag_run_id},
            5,
        ),
        "combined_empty_ids_with_dag_run": (
            {"snapshotIds": [], "dagRunId": dag_run_id},
            {"snapshotIds": [], "dagRunId": dag_run_id},
            1,
        ),
    }

    for case_id, (request_body, expected_upstream, purged_count) in valid_cases.items():
        captured: list[httpx.Request] = []
        client = _build_client(
            {("POST", source_path): (200, {"purgedCount": purged_count})},
            on_match=captured.append,
        )
        with client:
            response = client.post(public_path, json=request_body)
        assert response.status_code == 200, (case_id, response.text)
        assert response.json() == {"purgedCount": purged_count}, case_id
        assert len(captured) == 1, case_id
        assert captured[0].method == "POST", case_id
        assert captured[0].url.path == source_path, case_id
        assert decode_json(captured[0].content) == expected_upstream, case_id

    for bad_reply_name, bad_reply in (
        ("negative_count", {"purgedCount": -1}),
        ("boolean_count", {"purgedCount": True}),
        ("extra_field", {"purgedCount": 1, "extra": "nope"}),
    ):
        client = _build_client({("POST", source_path): (200, bad_reply)}, on_match=None)
        with client:
            response = client.post(public_path, json={"dagRunId": dag_run_id})
        assert response.status_code == 502, bad_reply_name
        assert response.json()["code"] == "orchestration_invalid_payload", bad_reply_name
        assert response.json()["workspace_id"] == _WORKSPACE_ID, bad_reply_name

    with _build_client({}, on_match=None) as client:
        valid_diag = client.post(
            "/diagnostics/contracts/orchestration.execution_snapshot_purge/validate",
            json={"value": {"purgedCount": 3}},
        )
        assert valid_diag.status_code == 200
        assert valid_diag.json()["valid"] is True


def test_snapshot_purge_rejects_empty_oversized_nil_and_unknown_payloads() -> None:
    """Reject empty, null, nil-UUID, oversized, and unknown-field purge payloads pre-call."""
    public_path = f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots/purge"
    adapter = TypeAdapter(PurgeExecutionSnapshotsRequest)
    nil_uuid = "00000000-0000-0000-0000-000000000000"
    valid_uuid = "00000000-0000-7000-8000-000000000024"

    invalid_cases: dict[str, dict[str, JsonValue]] = {
        "empty_object": {},
        "empty_snapshot_ids_only": {"snapshotIds": []},
        "null_dag_run": {"dagRunId": None},
        "empty_ids_and_null_dag_run": {"snapshotIds": [], "dagRunId": None},
        "nil_snapshot_id": {"snapshotIds": [nil_uuid]},
        "nil_dag_run_id": {"dagRunId": nil_uuid},
        "malformed_snapshot_id": {"snapshotIds": ["not-a-uuid"]},
        "oversized_snapshot_ids": {"snapshotIds": [valid_uuid] * 257},
        "unknown_field": {"snapshotIds": [valid_uuid], "extra": True},
    }

    for case_id, payload in invalid_cases.items():
        with pytest.raises(ValidationError):
            adapter.validate_python(payload)
        captured: list[httpx.Request] = []
        client = _build_client({}, on_match=captured.append)
        with client:
            response = client.post(public_path, json=payload)
        assert response.status_code == 422, case_id
        assert captured == [], case_id


def test_snapshot_prepare_rejects_retired_models_and_allows_active_models() -> None:
    """Reject GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, and Gemini 4 Argon on snapshot prepare while allowing active models."""
    source_path = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    public_path = f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots"
    snapshot_id = "00000000-0000-7000-8000-000000000012"
    base_body: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "snapshotId": snapshot_id,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "activityId": "00000000-0000-7000-8000-000000000013",
        "profileId": _PROFILE_ID,
        "profileRevision": 1,
        "resolvedEngine": "codex",
        "resolvedModel": "gpt-6.2-sol",
        "resolvedReasoning": None,
        "rolePromptDigestHex": None,
        "worktreePath": "/workspaces/autonomy/worker-1",
        "leaseId": "00000000-0000-7000-8000-000000000014",
        "leaseRevision": 1,
        "leaseExpiresAtMs": 90000,
        "mcpGrant": None,
        "permissions": {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        },
        "timeouts": {
            "startupTimeoutMs": 5000,
            "executionTimeoutMs": 60000,
            "terminationGraceMs": 5000,
        },
    }
    for retired_model in (
        "gpt-5.6-sol",
        "gpt-6-sol",
        "gpt-6-sol-high",
        "gemini-3.8-flash",
        "gemini-3-8-flash-high",
        "gemini-4-argon",
        "agy/gemini-4-argon",
        "gemini-4-argon-high",
    ):
        forwarded: list[httpx.Request] = []
        client = _build_client({}, on_match=forwarded.append)
        with client:
            response = client.post(public_path, json={**base_body, "resolvedModel": retired_model})
        assert response.status_code == 422, retired_model
        assert forwarded == [], retired_model

    source_result: dict[str, JsonValue] = {
        "committed": True,
        "rejectionCode": None,
        "detail": None,
        "record": {
            "snapshotId": snapshot_id,
            "workspaceId": _WORKSPACE_ID,
            "goalId": _GOAL_ID,
            "dagRevision": 2,
            "nodeId": _NODE_ID,
            "assignmentId": _ASSIGNMENT_ID,
            "attempt": 0,
            "state": {
                "status": "PREPARED",
                "ownership": None,
                "exitCode": None,
                "unknownReason": None,
                "observedAtMs": None,
            },
            "revision": 1,
            "updatedAtMs": 1900,
        },
    }
    for active_model in (
        "gpt-6.1-sol",
        "gpt-6.2-sol",
        "gemini-helium",
        "claude-opus-5-6",
        "claude-sonnet-5-6",
    ):
        captured: list[httpx.Request] = []
        client = _build_client(
            {("POST", source_path): (200, source_result)},
            on_match=captured.append,
        )
        with client:
            response = client.post(public_path, json={**base_body, "resolvedModel": active_model})
        assert response.status_code == 200, active_model
        assert len(captured) == 1, active_model
