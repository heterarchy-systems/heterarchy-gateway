"""Exercise all Gateway Forge DAG-run command routes against typed source replies."""

import json

import httpx
import pytest
from pydantic import ValidationError

from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetResult,
    ForgeDagRunSettleResult,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeCommandRequest,
    ForgeDagRunPurgeResult,
    ForgeDagRunWorkspaceGetResult,
    ForgeDagRunWorkspaceReceiptResult,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json

type RouteResponseTable = dict[tuple[str, str], tuple[int, JsonValue]]

_LOCATION_ID = "10000000-0000-0000-0000-000000000001"
_WORKSPACE_ID = "20000000-0000-0000-0000-000000000002"
_SESSION_ID = "30000000-0000-0000-0000-000000000003"
_DAG_RUN_ID = "40000000-0000-0000-0000-000000000004"
_MEMBER_ID = "50000000-0000-0000-0000-000000000005"
_SETTLEMENT_ID = "60000000-0000-0000-0000-000000000006"
_COORDINATOR_ID = "90000000-0000-0000-0000-000000000009"


def _scope() -> JsonObject:
    return {
        "workspace_id": _WORKSPACE_ID,
        "workspace_revision": 2,
        "locator": {
            "location_id": _LOCATION_ID,
            "expected_revision": 1,
            "relative_root": ".",
        },
    }


def _actor() -> JsonObject:
    return {
        "session_id": _SESSION_ID,
        "principal": {"kind": "trusted_stdio", "token_id": None, "grant_id": None},
        "workspace_id": _WORKSPACE_ID,
    }


def _receipt() -> JsonObject:
    return {
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
        "mode": "inherit",
        "worktree_path": ".codex/dag_run/member-1",
        "provisioned_at_ms": 100,
        "initial_tree_blake3": "a" * 64,
        "initial_file_count": 3,
        "input_commit_oid": "input-commit",
    }


def _settlement_receipt() -> JsonObject:
    return {
        "settlement_id": str(_SETTLEMENT_ID),
        "dag_run_id": _DAG_RUN_ID,
        "state": "applied",
        "settled_at_ms": 200,
        "baseline_commit_oid": "baseline",
        "converged_commit_oid": "converged",
        "baseline_tree_blake3": "b" * 64,
        "settled_tree_blake3": "c" * 64,
        "converged_diff_digest": "d" * 64,
        "settled_file_count": 4,
        "upserted_paths": ["src/new.rs"],
        "deleted_paths": [],
    }


def _success(request_id: str, result: JsonObject) -> JsonObject:
    return {"forge_api": 1, "request_id": request_id, "ok": True, "result": result}


def _failure(
    request_id: str, code: str, category: str, action: str, readback: JsonObject | None
) -> JsonObject:
    return {
        "forge_api": 1,
        "request_id": request_id,
        "ok": False,
        "error": {
            "code": code,
            "message": "The source rejected this command.",
            "category": category,
            "retryable": False,
            "recovery_action": action,
            "recovery_hint": "",
            "readback": readback,
        },
    }


def _command_body(request_id: str, operation: str, payload: JsonObject) -> JsonObject:
    return {"forge_api": 1, "request_id": request_id, "op": operation, "payload": payload}


def test_dag_run_routes_forward_typed_payloads_and_normalize_source_omissions() -> None:
    from tests.shared.gateway_test_builder import GatewayTestClientBuilder

    cases: dict[str, tuple[str, str, JsonObject, JsonObject]] = {
        "workspace_provision": (
            "/forges/dag-runs/workspaces/provision",
            "dag_run.workspace_provision",
            {
                "scope": _scope(),
                "actor": _actor(),
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "mode": "inherit",
                "candidate_commit_oid": None,
                "observed_at_ms": 100,
            },
            _receipt(),
        ),
        "workspace_get": (
            "/forges/dag-runs/workspaces/inspect",
            "dag_run.workspace_get",
            {
                "scope": _scope(),
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
            },
            {
                "workspace_id": _WORKSPACE_ID,
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "found": False,
            },
        ),
        "member_capture": (
            "/forges/dag-runs/members/capture",
            "dag_run.member_capture",
            {
                "scope": _scope(),
                "actor": _actor(),
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "captured_at_ms": 150,
            },
            {
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "mode": "inherit",
                "input_commit_oid": "input-commit",
                "output_commit_oid": "output-commit",
                "initial_tree_blake3": "a" * 64,
                "final_tree_blake3": "e" * 64,
                "final_file_count": 4,
                "changed_paths": ["src/new.rs"],
                "diff_digest": "f" * 64,
                "captured_at_ms": 150,
            },
        ),
        "converge": (
            "/forges/dag-runs/converge",
            "dag_run.converge",
            {
                "scope": _scope(),
                "actor": _actor(),
                "dag_run_id": _DAG_RUN_ID,
                "candidates": [
                    {
                        "member_id": _MEMBER_ID,
                        "expected_output_commit_oid": None,
                        "expected_diff_digest": None,
                    }
                ],
                "observed_at_ms": 160,
            },
            {
                "status": "conflict",
                "dag_run_id": _DAG_RUN_ID,
                "conflicting_member_id": _MEMBER_ID,
                "details": ["member output differs"],
            },
        ),
        "settle": (
            "/forges/dag-runs/settle",
            "dag_run.settle",
            {
                "scope": _scope(),
                "activity_id": None,
                "actor": _actor(),
                "coordinator_agent_id": _COORDINATOR_ID,
                "dag_run_id": _DAG_RUN_ID,
                "settlement_id": _SETTLEMENT_ID,
                "converged_commit_oid": "converged",
                "expected_diff_digest": None,
                "settled_at_ms": 200,
            },
            {"receipt": _settlement_receipt()},
        ),
        "settlement_get": (
            "/forges/dag-runs/settlements/inspect",
            "dag_run.settlement_get",
            {"scope": _scope(), "dag_run_id": _DAG_RUN_ID},
            {"workspace_id": _WORKSPACE_ID, "dag_run_id": _DAG_RUN_ID},
        ),
        "purge": (
            "/forges/dag-runs/purge",
            "dag_run.purge",
            {"scope": _scope(), "actor": _actor(), "dag_run_id": _DAG_RUN_ID},
            {"workspace_id": _WORKSPACE_ID, "dag_run_id": _DAG_RUN_ID, "purged": True},
        ),
    }

    routes: RouteResponseTable = {}
    request_envelopes_by_path: dict[str, JsonObject] = {}
    expected_upstream_by_path: dict[str, JsonObject] = {}
    for name, (_, operation, _payload, result) in cases.items():
        request_id = f"aaaaaaaa-aaaa-aaaa-aaaa-{len(name):012d}"
        path = f"/api/v1/commands/{operation}"
        routes[("POST", path)] = (200, _success(request_id, result))
        request_envelopes_by_path[path] = {
            "forge_api": 1,
            "request_id": request_id,
            "op": operation,
            "payload": _payload,
        }
        expected_payload: JsonObject = {key: value for key, value in _payload.items()}
        if "actor" in expected_payload:
            expected_payload["actor"] = {
                "session_id": _SESSION_ID,
                "principal": {"kind": "trusted_stdio"},
                "workspace_id": _WORKSPACE_ID,
            }
        if operation == "dag_run.converge":
            expected_payload["candidates"] = [{"member_id": _MEMBER_ID}]
        expected_upstream_by_path[path] = {
            "forge_api": 1,
            "request_id": request_id,
            "op": operation,
            "payload": expected_payload,
        }

    received: list[tuple[str, str | None, JsonObject]] = []

    def record_request(request: httpx.Request) -> None:
        payload = decode_json(request.content)
        assert isinstance(payload, dict)
        received.append((request.url.path, request.headers.get("authorization"), payload))

    with (
        GatewayTestClientBuilder()
        .with_route_table(routes, on_match=record_request)
        .build_client() as client
    ):
        responses = {
            name: client.post(
                route,
                json=request_envelopes_by_path[f"/api/v1/commands/{operation}"],
                headers={"Authorization": "Bearer forge-token"},
            )
            for name, (route, operation, _, _) in cases.items()
        }

    assert {name: response.status_code for name, response in responses.items()} == dict.fromkeys(
        cases,
        200,
    ), {name: response.json() for name, response in responses.items()}
    assert responses["converge"].json()["result"]["status"] == "conflict"
    assert responses["workspace_get"].json()["result"]["receipt"] is None
    assert responses["settle"].json()["result"]["outbox_sequence"] is None
    assert responses["settlement_get"].json()["result"]["receipt"] is None
    assert responses["settlement_get"].json()["result"]["outbox_entry"] is None
    assert len(received) == len(cases)
    assert all(authorization == "Bearer forge-token" for _, authorization, _ in received)
    for path, _, envelope in received:
        assert envelope == expected_upstream_by_path[path]


def test_dag_run_response_schemas_require_nullable_source_fields_at_public_boundary() -> None:
    provision_response = _receipt()
    with pytest.raises(ValidationError):
        ForgeDagRunWorkspaceReceiptResult.model_validate_json(json.dumps(provision_response))

    workspace_lookup = {
        "workspace_id": _WORKSPACE_ID,
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
        "found": False,
    }
    with pytest.raises(ValidationError):
        ForgeDagRunWorkspaceGetResult.model_validate_json(json.dumps(workspace_lookup))

    receipt = _settlement_receipt()
    with pytest.raises(ValidationError):
        ForgeDagRunSettleResult.model_validate_json(json.dumps({"receipt": receipt}))

    with pytest.raises(ValidationError):
        ForgeDagRunSettlementGetResult.model_validate_json(
            json.dumps({"workspace_id": _WORKSPACE_ID, "dag_run_id": _DAG_RUN_ID})
        )

    with pytest.raises(ValidationError):
        ForgeDagRunPurgeResult.model_validate_json(
            json.dumps({"workspace_id": _WORKSPACE_ID, "dag_run_id": _DAG_RUN_ID, "purged": 1})
        )

    with pytest.raises(ValidationError):
        ForgeDagRunPurgeCommandRequest.model_validate_json(
            json.dumps(
                {
                    "forge_api": True,
                    "request_id": "aaaaaaaa-aaaa-aaaa-aaaa-000000000001",
                    "op": "dag_run.purge",
                    "payload": {
                        "scope": _scope(),
                        "actor": _actor(),
                        "dag_run_id": _DAG_RUN_ID,
                    },
                }
            )
        )


def test_dag_run_routes_preserve_unknown_conflict_and_corrupt_result_semantics() -> None:
    from tests.shared.gateway_test_builder import GatewayTestClientBuilder

    unknown_request_id = "aaaaaaaa-aaaa-aaaa-aaaa-000000000101"
    conflict_request_id = "aaaaaaaa-aaaa-aaaa-aaaa-000000000102"
    corrupt_request_id = "aaaaaaaa-aaaa-aaaa-aaaa-000000000103"
    unknown_payload: JsonObject = {
        "scope": _scope(),
        "actor": _actor(),
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
        "mode": "inherit",
        "candidate_commit_oid": None,
        "observed_at_ms": 100,
    }
    conflict_payload: JsonObject = {
        "scope": _scope(),
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
    }
    corrupt_payload: JsonObject = {
        "scope": _scope(),
        "actor": _actor(),
        "dag_run_id": _DAG_RUN_ID,
    }
    unknown_readback: JsonObject = {
        "kind": "dag_run_workspace",
        "workspace_id": _WORKSPACE_ID,
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
    }
    routes: RouteResponseTable = {
        ("POST", "/api/v1/commands/dag_run.workspace_provision"): (
            202,
            _failure(
                unknown_request_id,
                "UNKNOWN_OUTCOME",
                "unknown_outcome",
                "read_back",
                unknown_readback,
            ),
        ),
        ("POST", "/api/v1/commands/dag_run.workspace_get"): (
            409,
            _failure(
                conflict_request_id,
                "WORKSPACE_IDENTITY_CONFLICT",
                "workspace_state",
                "inspect_workspace",
                None,
            ),
        ),
        ("POST", "/api/v1/commands/dag_run.purge"): (
            200,
            _success(
                corrupt_request_id,
                {
                    "workspace_id": _WORKSPACE_ID,
                    "dag_run_id": _DAG_RUN_ID,
                    "purged": 1,
                },
            ),
        ),
    }
    with GatewayTestClientBuilder().with_route_table(routes).build_client() as client:
        unknown = client.post(
            "/forges/dag-runs/workspaces/provision",
            json=_command_body(
                unknown_request_id,
                "dag_run.workspace_provision",
                unknown_payload,
            ),
            headers={"Authorization": "Bearer forge-token"},
        )
        conflict = client.post(
            "/forges/dag-runs/workspaces/inspect",
            json=_command_body(conflict_request_id, "dag_run.workspace_get", conflict_payload),
            headers={"Authorization": "Bearer forge-token"},
        )
        corrupt = client.post(
            "/forges/dag-runs/purge",
            json=_command_body(corrupt_request_id, "dag_run.purge", corrupt_payload),
            headers={"Authorization": "Bearer forge-token"},
        )

    assert unknown.status_code == 202
    assert unknown.json()["error"]["code"] == "UNKNOWN_OUTCOME"
    assert unknown.json()["error"]["readback"] == unknown_readback
    assert unknown.json()["request_id"] == unknown_request_id
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "WORKSPACE_IDENTITY_CONFLICT"
    assert conflict.json()["request_id"] == conflict_request_id
    assert corrupt.status_code == 502
    assert corrupt.json()["code"] == "forge_invalid_payload"
    assert corrupt.json()["request_id"] == corrupt_request_id


def test_dag_run_routes_reject_source_identity_mismatches_per_operation_fixture() -> None:
    from tests.shared.gateway_test_builder import GatewayTestClientBuilder

    foreign_workspace_id = "21000000-0000-0000-0000-000000000021"
    foreign_run_id = "41000000-0000-0000-0000-000000000041"
    foreign_member_id = "51000000-0000-0000-0000-000000000051"
    workspace_payload: JsonObject = {
        "scope": _scope(),
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
    }
    settlement_payload: JsonObject = {"scope": _scope(), "dag_run_id": _DAG_RUN_ID}
    mismatched_receipt = _receipt()
    mismatched_receipt["member_id"] = foreign_member_id
    mismatched_mode_receipt = _receipt()
    mismatched_mode_receipt["mode"] = "share"
    mismatched_settlement_receipt = _settlement_receipt()
    mismatched_settlement_receipt["dag_run_id"] = foreign_run_id
    mismatched_converged_commit = _settlement_receipt()
    mismatched_converged_commit["converged_commit_oid"] = "other-converged-commit"
    mismatched_outbox_entry: JsonObject = {
        "sequence": 1,
        "migration_id": "61000000-0000-0000-0000-000000000062",
        "destination_id": "61000000-0000-0000-0000-000000000063",
        "workspace_id": _WORKSPACE_ID,
        "fact": {
            "kind": "dag_run_settled",
            "settlement_id": _SETTLEMENT_ID,
            "workspace_id": foreign_workspace_id,
            "activity_id": None,
            "dag_run_id": _DAG_RUN_ID,
            "settled_file_count": 4,
            "settled_tree_digest": "a" * 64,
            "converged_diff_digest": "b" * 64,
            "coordinator_agent_id": _COORDINATOR_ID,
            "coordinator_session_id": None,
            "settled_at_ms": 200,
        },
    }
    mismatch_cases: dict[str, tuple[str, str, JsonObject]] = {
        "workspace_outer_identity": (
            "/forges/dag-runs/workspaces/inspect",
            "dag_run.workspace_get",
            {
                "workspace_id": foreign_workspace_id,
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "found": False,
            },
        ),
        "workspace_nested_receipt_identity": (
            "/forges/dag-runs/workspaces/inspect",
            "dag_run.workspace_get",
            {
                "workspace_id": _WORKSPACE_ID,
                "dag_run_id": _DAG_RUN_ID,
                "member_id": _MEMBER_ID,
                "found": True,
                "receipt": mismatched_receipt,
            },
        ),
        "settlement_nested_receipt_identity": (
            "/forges/dag-runs/settlements/inspect",
            "dag_run.settlement_get",
            {
                "workspace_id": _WORKSPACE_ID,
                "dag_run_id": _DAG_RUN_ID,
                "receipt": mismatched_settlement_receipt,
                "outbox_entry": None,
            },
        ),
        "settlement_nested_fact_workspace": (
            "/forges/dag-runs/settlements/inspect",
            "dag_run.settlement_get",
            {
                "workspace_id": _WORKSPACE_ID,
                "dag_run_id": _DAG_RUN_ID,
                "receipt": None,
                "outbox_entry": mismatched_outbox_entry,
            },
        ),
        "provision_mode_mismatch": (
            "/forges/dag-runs/workspaces/provision",
            "dag_run.workspace_provision",
            mismatched_mode_receipt,
        ),
        "capture_run_member": (
            "/forges/dag-runs/members/capture",
            "dag_run.member_capture",
            {
                "dag_run_id": foreign_run_id,
                "member_id": _MEMBER_ID,
                "mode": "inherit",
                "input_commit_oid": "input-commit",
                "output_commit_oid": "output-commit",
                "initial_tree_blake3": "a" * 64,
                "final_tree_blake3": "e" * 64,
                "final_file_count": 4,
                "changed_paths": ["src/new.rs"],
                "diff_digest": "f" * 64,
                "captured_at_ms": 150,
            },
        ),
        "convergence_run": (
            "/forges/dag-runs/converge",
            "dag_run.converge",
            {
                "status": "conflict",
                "dag_run_id": foreign_run_id,
                "conflicting_member_id": _MEMBER_ID,
                "details": ["member output differs"],
            },
        ),
        "settlement_converged_commit": (
            "/forges/dag-runs/settle",
            "dag_run.settle",
            {"receipt": mismatched_converged_commit},
        ),
        "purge_workspace": (
            "/forges/dag-runs/purge",
            "dag_run.purge",
            {"workspace_id": foreign_workspace_id, "dag_run_id": _DAG_RUN_ID, "purged": True},
        ),
    }
    request_payloads: dict[str, JsonObject] = {
        "workspace_outer_identity": workspace_payload,
        "workspace_nested_receipt_identity": workspace_payload,
        "settlement_nested_receipt_identity": settlement_payload,
        "settlement_nested_fact_workspace": settlement_payload,
        "provision_mode_mismatch": {
            "scope": _scope(),
            "actor": _actor(),
            "dag_run_id": _DAG_RUN_ID,
            "member_id": _MEMBER_ID,
            "mode": "inherit",
            "candidate_commit_oid": None,
            "observed_at_ms": 100,
        },
        "capture_run_member": {
            "scope": _scope(),
            "actor": _actor(),
            "dag_run_id": _DAG_RUN_ID,
            "member_id": _MEMBER_ID,
            "captured_at_ms": 150,
        },
        "convergence_run": {
            "scope": _scope(),
            "actor": _actor(),
            "dag_run_id": _DAG_RUN_ID,
            "candidates": [],
            "observed_at_ms": 160,
        },
        "settlement_converged_commit": {
            "scope": _scope(),
            "activity_id": None,
            "actor": _actor(),
            "coordinator_agent_id": _COORDINATOR_ID,
            "dag_run_id": _DAG_RUN_ID,
            "settlement_id": _SETTLEMENT_ID,
            "converged_commit_oid": "converged",
            "expected_diff_digest": None,
            "settled_at_ms": 200,
        },
        "purge_workspace": {"scope": _scope(), "actor": _actor(), "dag_run_id": _DAG_RUN_ID},
    }

    for index, (case_name, (route, operation, result)) in enumerate(mismatch_cases.items(), 1):
        request_id = f"bbbbbbbb-bbbb-bbbb-bbbb-{index:012d}"
        upstream_path = f"/api/v1/commands/{operation}"
        routes: RouteResponseTable = {
            ("POST", upstream_path): (200, _success(request_id, result)),
        }
        with GatewayTestClientBuilder().with_route_table(routes).build_client() as client:
            response = client.post(
                route,
                json=_command_body(request_id, operation, request_payloads[case_name]),
                headers={"Authorization": "Bearer forge-token"},
            )

        assert response.status_code == 502
        assert response.json()["code"] == "forge_invalid_payload"
        assert response.json()["request_id"] == request_id


def test_settlement_get_accepts_matching_receipt_and_outbox_identity() -> None:
    from tests.shared.gateway_test_builder import GatewayTestClientBuilder

    request_id = "cccccccc-cccc-cccc-cccc-000000000001"
    receipt = _settlement_receipt()
    result: JsonObject = {
        "workspace_id": _WORKSPACE_ID,
        "dag_run_id": _DAG_RUN_ID,
        "receipt": receipt,
        "outbox_entry": {
            "sequence": 1,
            "migration_id": "61000000-0000-0000-0000-000000000062",
            "destination_id": "61000000-0000-0000-0000-000000000063",
            "workspace_id": _WORKSPACE_ID,
            "fact": {
                "kind": "dag_run_settled",
                "settlement_id": _SETTLEMENT_ID,
                "workspace_id": _WORKSPACE_ID,
                "activity_id": None,
                "dag_run_id": _DAG_RUN_ID,
                "settled_file_count": 4,
                "settled_tree_digest": "a" * 64,
                "converged_diff_digest": "b" * 64,
                "coordinator_agent_id": _COORDINATOR_ID,
                "coordinator_session_id": None,
                "settled_at_ms": 200,
            },
        },
    }
    routes: RouteResponseTable = {
        ("POST", "/api/v1/commands/dag_run.settlement_get"): (200, _success(request_id, result)),
    }
    with GatewayTestClientBuilder().with_route_table(routes).build_client() as client:
        response = client.post(
            "/forges/dag-runs/settlements/inspect",
            json=_command_body(
                request_id,
                "dag_run.settlement_get",
                {"scope": _scope(), "dag_run_id": _DAG_RUN_ID},
            ),
            headers={"Authorization": "Bearer forge-token"},
        )

    assert response.status_code == 200
    assert response.json()["result"]["receipt"]["settlement_id"] == _SETTLEMENT_ID
    assert response.json()["result"]["outbox_entry"]["fact"]["settlement_id"] == _SETTLEMENT_ID


def test_unknown_outcome_rejects_readback_for_another_dag_run_workspace() -> None:
    from tests.shared.gateway_test_builder import GatewayTestClientBuilder

    request_id = "cccccccc-cccc-cccc-cccc-000000000002"
    foreign_readback: JsonObject = {
        "kind": "dag_run_workspace",
        "workspace_id": "21000000-0000-0000-0000-000000000021",
        "dag_run_id": _DAG_RUN_ID,
        "member_id": _MEMBER_ID,
    }
    routes: RouteResponseTable = {
        ("POST", "/api/v1/commands/dag_run.workspace_provision"): (
            202,
            _failure(
                request_id,
                "UNKNOWN_OUTCOME",
                "unknown_outcome",
                "read_back",
                foreign_readback,
            ),
        ),
    }
    with GatewayTestClientBuilder().with_route_table(routes).build_client() as client:
        response = client.post(
            "/forges/dag-runs/workspaces/provision",
            json=_command_body(
                request_id,
                "dag_run.workspace_provision",
                {
                    "scope": _scope(),
                    "actor": _actor(),
                    "dag_run_id": _DAG_RUN_ID,
                    "member_id": _MEMBER_ID,
                    "mode": "inherit",
                    "candidate_commit_oid": None,
                    "observed_at_ms": 100,
                },
            ),
            headers={"Authorization": "Bearer forge-token"},
        )

    assert response.status_code == 502
    assert response.json()["code"] == "forge_invalid_payload"
    assert response.json()["request_id"] == request_id
