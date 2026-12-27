"""Forge command-envelope route contracts and Source passthrough behavior."""

import httpx
import pytest
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_REQUEST_ID = "11111111-1111-4111-8111-111111111111"
_OTHER_REQUEST_ID = "22222222-2222-4222-8222-222222222222"
_LOCATION_ID = "33333333-3333-4333-8333-333333333333"
_WORKSPACE_ID = "44444444-4444-4444-8444-444444444444"
_OTHER_WORKSPACE_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

_LOCATION_LIST_REQUEST: dict[str, JsonValue] = {
    "forge_api": 1,
    "request_id": _REQUEST_ID,
    "op": "location.list",
    "payload": {},
}


def _post_location_list(
    *, status_code: int, reply: dict[str, JsonValue]
) -> tuple[httpx.Response, list[httpx.Request]]:
    """Send the canonical location.list request against one fixed Source reply."""
    forwarded: list[httpx.Request] = []
    client = (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/location.list"): (status_code, reply)},
            on_match=forwarded.append,
        )
        .build_client()
    )
    client.headers["Authorization"] = "Bearer forge-contract-test"
    with client:
        response = client.post("/forges/locations/list", json=_LOCATION_LIST_REQUEST)
    return (response, forwarded)


def _location_list_reply(*, entry: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Build a successful Source location.list envelope holding one entry."""
    return {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": True,
        "result": {"entries": [entry]},
    }


_LOCATION_ENTRY: dict[str, JsonValue] = {
    "location_id": _LOCATION_ID,
    "display_name": "Project files",
    "revision": 2,
    "state": "enabled",
}


def test_forge_location_list_preserves_typed_envelope() -> None:
    reply = _location_list_reply(entry=_LOCATION_ENTRY)
    response, forwarded = _post_location_list(status_code=200, reply=reply)

    assert response.status_code == 200
    assert response.json() == reply
    assert len(forwarded) == 1
    assert decode_json(forwarded[0].content) == _LOCATION_LIST_REQUEST
    assert forwarded[0].headers["authorization"] == "Bearer forge-contract-test"


def test_forge_unknown_outcome_keeps_202_and_only_the_known_readbacks() -> None:
    error: dict[str, JsonValue] = {
        "code": "UNKNOWN_OUTCOME",
        "message": "the command outcome is unknown; the admitted effect may have committed",
        "category": "unknown_outcome",
        "retryable": False,
        "recovery_action": "read_back",
        "recovery_hint": "",
        "readback": None,
    }
    envelope: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": False,
        "error": error,
    }
    removal: dict[str, JsonValue] = {
        "kind": "location_removal",
        "location_id": _LOCATION_ID,
        "expected_revision": 1,
        "mode": "list_only",
        "expected_root_fingerprint": None,
        "expected_state": None,
    }
    registration: dict[str, JsonValue] = {
        "kind": "workspace_registration",
        "locator": f"hf1:{_LOCATION_ID}:1:cmVwbw",
        "proposed_workspace_id": _WORKSPACE_ID,
        "expected_root_fingerprint": "b" * 32,
    }
    for readback in (None, removal, registration):
        reply: dict[str, JsonValue] = {**envelope, "error": {**error, "readback": readback}}
        preserved, forwarded = _post_location_list(status_code=202, reply=reply)
        assert preserved.status_code == 202, readback
        assert preserved.json() == reply
        assert len(forwarded) == 1

    foreign_readbacks: dict[str, JsonValue] = {
        "unknown_kind": {"kind": "dag_run_settlement"},
        "extra_field": {**registration, "expected_state": None},
        "missing_field": {key: value for key, value in removal.items() if key != "mode"},
    }
    for name, foreign in foreign_readbacks.items():
        rejected, _ = _post_location_list(
            status_code=202, reply={**envelope, "error": {**error, "readback": foreign}}
        )
        assert rejected.status_code == 502, name
        assert rejected.json()["code"] == "forge_invalid_payload", name


def test_forge_corrupt_envelopes_and_results_map_to_sanitized_502() -> None:
    valid = _location_list_reply(entry=_LOCATION_ENTRY)
    cases: dict[str, dict[str, JsonValue]] = {
        "mismatched_request_id": {**valid, "request_id": _OTHER_REQUEST_ID},
        "numeric_success_flag": {**valid, "ok": 1},
        "missing_location_identity": _location_list_reply(
            entry={key: value for key, value in _LOCATION_ENTRY.items() if key != "location_id"}
        ),
        "location_revision_overflow": _location_list_reply(
            entry={**_LOCATION_ENTRY, "revision": 2**65}
        ),
    }
    for name, reply in cases.items():
        response, _ = _post_location_list(status_code=200, reply=reply)
        assert response.status_code == 502, name
        assert response.json()["code"] == "forge_invalid_payload", name


def test_forge_invalid_location_payload_is_rejected_before_upstream_call() -> None:
    forwarded_paths: list[str] = []
    client = (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/location.list"): (200, {})},
            on_match=lambda request: forwarded_paths.append(request.url.path),
        )
        .build_client()
    )
    invalid_cases: dict[str, dict[str, JsonValue]] = {
        "unexpected_payload_field": {
            "forge_api": 1,
            "request_id": _REQUEST_ID,
            "op": "location.list",
            "payload": {"unexpected": "field"},
        },
        "boolean_api_version": {
            "forge_api": True,
            "request_id": _REQUEST_ID,
            "op": "location.list",
            "payload": {},
        },
        "operation_mismatch": {
            "forge_api": 1,
            "request_id": _REQUEST_ID,
            "op": "workspace.inventory",
            "payload": {},
        },
    }
    with client:
        responses = {
            name: client.post("/forges/locations/list", json=request_body)
            for name, request_body in invalid_cases.items()
        }

    assert all(response.status_code == 422 for response in responses.values())
    assert forwarded_paths == []


@pytest.mark.parametrize(
    ("status_code", "error"),
    [
        (
            400,
            {
                "code": "AUTH_FAILED",
                "message": "authentication failed",
                "category": "authentication",
                "retryable": False,
                "recovery_action": "authenticate",
            },
        ),
        (
            400,
            {
                "code": "INVALID_INPUT",
                "message": "request body could not be decoded",
                "category": "input_validation",
                "retryable": False,
                "recovery_action": "correct_input",
            },
        ),
        (
            503,
            {
                "code": "CAPACITY_EXCEEDED",
                "message": "the requested boundary is at capacity",
                "category": "capacity",
                "retryable": True,
                "recovery_action": "wait_for_capacity",
                "recovery_hint": (
                    "the admission boundary (shutting down) bound is saturated; "
                    "retry after bounded backoff"
                ),
            },
        ),
    ],
    ids=("auth", "invalid-json", "capacity"),
)
def test_forge_pre_envelope_rejection_preserves_nil_source_request_id(
    status_code: int, error: dict[str, JsonValue]
) -> None:
    error_envelope: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": "00000000-0000-0000-0000-000000000000",
        "ok": False,
        "error": {"recovery_hint": "", "readback": None, **error},
    }
    response, _ = _post_location_list(status_code=status_code, reply=error_envelope)

    assert response.status_code == status_code
    assert response.json() == error_envelope


def test_forge_workspace_scope_snapshot_projects_registered_entries_without_host_paths() -> None:
    """Project registered root and direct-child workspaces while stripping host-path metadata."""
    request_body: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "op": "workspace.scope_snapshot",
        "payload": {"location_id": _LOCATION_ID, "expected_revision": 2},
    }
    root_locator = f"hf1:{_LOCATION_ID}:2:Lg"
    child_locator = f"hf1:{_LOCATION_ID}:2:cHJvamVjdA"
    inventory_reply: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": True,
        "result": {
            "location_id": _LOCATION_ID,
            "location_revision": 2,
            "entries": [
                {
                    "status": "registered",
                    "locator": root_locator,
                    "display_name": "Root Workspace",
                    "workspace": {
                        "workspace_id": _WORKSPACE_ID,
                        "workspace_revision": 4,
                        "location_id": _LOCATION_ID,
                        "root_path_base64": "L3RtcC9yb290",
                        "root_fingerprint": "a" * 32,
                        "created_at_ms": 100,
                        "updated_at_ms": 200,
                    },
                },
                {
                    "status": "registered",
                    "locator": child_locator,
                    "display_name": "Child Workspace",
                    "workspace": {
                        "workspace_id": _OTHER_WORKSPACE_ID,
                        "workspace_revision": 7,
                        "location_id": _LOCATION_ID,
                        "root_path_base64": "L3RtcC9yb290L3Byb2plY3Q",
                        "root_fingerprint": "b" * 32,
                        "created_at_ms": 150,
                        "updated_at_ms": 250,
                    },
                },
                {
                    "status": "unavailable",
                    "locator": f"hf1:{_LOCATION_ID}:2:bWlzc2luZw",
                    "reason": "CONTROL_WORKSPACE_STATE_UNAVAILABLE",
                    "known_workspace_id": None,
                },
            ],
        },
    }
    forwarded: list[tuple[str, JsonValue]] = []

    def record_request(request: httpx.Request) -> None:
        forwarded.append((request.url.path, decode_json(request.content)))

    with (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/workspace.inventory"): (200, inventory_reply)},
            on_match=record_request,
        )
        .build_client()
    ) as client:
        response = client.post("/forges/workspaces/scope-snapshot", json=request_body)

    assert response.status_code == 200, response.text
    assert forwarded == [
        (
            "/api/v1/commands/workspace.inventory",
            {
                "forge_api": 1,
                "request_id": _REQUEST_ID,
                "op": "workspace.inventory",
                "payload": {"location_id": _LOCATION_ID, "expected_revision": 2},
            },
        )
    ]
    assert response.json() == {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": True,
        "result": {
            "entries": [
                {
                    "locator": root_locator,
                    "display_name": "Root Workspace",
                    "workspace_id": _WORKSPACE_ID,
                    "workspace_revision": 4,
                },
                {
                    "locator": child_locator,
                    "display_name": "Child Workspace",
                    "workspace_id": _OTHER_WORKSPACE_ID,
                    "workspace_revision": 7,
                },
            ],
        },
    }
    raw_body = response.text
    for forbidden_token in ("root_path_base64", "root_fingerprint", "L3RtcC9yb290", "unavailable"):
        assert forbidden_token not in raw_body

    stale_reply: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": False,
        "error": {
            "code": "STALE_REVISION",
            "message": "the Location revision is stale",
            "category": "revision_conflict",
            "retryable": False,
            "recovery_action": "refresh_workspace",
            "recovery_hint": "",
            "readback": None,
        },
    }
    with (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/workspace.inventory"): (409, stale_reply)}, on_match=None
        )
        .build_client()
    ) as client:
        stale_response = client.post("/forges/workspaces/scope-snapshot", json=request_body)
    assert stale_response.status_code == 409
    assert stale_response.json()["error"]["code"] == "STALE_REVISION"
