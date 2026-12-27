"""Contract tests for the execution-snapshot purge route."""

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
