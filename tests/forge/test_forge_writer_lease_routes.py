"""Source identity and strict-envelope contracts for Writer Lease readback."""

import httpx
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_REQUEST_ID = "11111111-1111-4111-8111-111111111111"
_LOCATION_ID = "33333333-3333-4333-8333-333333333333"
_WORKSPACE_ID = "44444444-4444-4444-8444-444444444444"
_ACTIVITY_ID = "55555555-5555-4555-8555-555555555555"
_AGENT_ID = "66666666-6666-4666-8666-666666666666"
_SESSION_ID = "77777777-7777-4777-8777-777777777777"
_WRITER_LEASE_ID = "88888888-8888-4888-8888-888888888888"
_OTHER_ID = "99999999-9999-4999-8999-999999999999"
_SCOPE: dict[str, JsonValue] = {
    "workspace_id": _WORKSPACE_ID,
    "workspace_revision": 4,
    "locator": {
        "location_id": _LOCATION_ID,
        "expected_revision": 2,
        "relative_root": "project",
    },
}


def test_writer_lease_get_forwards_revision_fence_and_preserves_native_projection() -> None:
    request_body: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "op": "writer_lease.get",
        "payload": {
            "scope": _SCOPE,
            "writer_lease_id": _WRITER_LEASE_ID,
            "expected_revision": 3,
        },
    }
    projection: dict[str, JsonValue] = {
        "found": True,
        "scope": _SCOPE,
        "writer_lease_id": _WRITER_LEASE_ID,
        "workspace_id": _WORKSPACE_ID,
        "activity_id": _ACTIVITY_ID,
        "owner_activity_id": _ACTIVITY_ID,
        "agent_id": _AGENT_ID,
        "session_id": _SESSION_ID,
        "owner_session_id": _SESSION_ID,
        "revision": 3,
        "state": "active",
        "observed_at_ms": 200,
        "status": "active",
        "blocking_reason": None,
        "recovery_action": "none",
        "acquired_at_ms": 100,
        "updated_at_ms": 150,
        "lease_until_ms": 500,
        "scopes": [{"kind": "exact_path", "path_base64": "UkVBRE1F"}],
        "total_scope_count": 1,
        "scope_offset": 0,
        "next_scope_offset": None,
        "scope_page_limit": 16,
    }
    source_reply: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": True,
        "result": projection,
    }
    forwarded: list[tuple[str, str, JsonValue, str | None]] = []

    def record_request(request: httpx.Request) -> None:
        forwarded.append(
            (
                request.method,
                request.url.path,
                decode_json(request.content),
                request.headers.get("authorization"),
            )
        )

    client = (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/writer_lease.get"): (200, source_reply)},
            on_match=record_request,
        )
        .build_client()
    )
    client.headers["Authorization"] = "Bearer forge-writer-lease-test"
    with client:
        response = client.post("/forges/writer-leases/get", json=request_body)

    assert response.status_code == 200
    assert response.json()["result"] == projection
    assert forwarded == [
        (
            "POST",
            "/api/v1/commands/writer_lease.get",
            {
                "forge_api": 1,
                "request_id": _REQUEST_ID,
                "op": "writer_lease.get",
                "payload": {
                    "scope": _SCOPE,
                    "writer_lease_id": _WRITER_LEASE_ID,
                    "expected_revision": 3,
                    "scope_offset": 0,
                },
            },
            "Bearer forge-writer-lease-test",
        ),
    ]


def test_writer_lease_get_preserves_explicit_source_miss() -> None:
    request_body: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "op": "writer_lease.get",
        "payload": {
            "scope": _SCOPE,
            "writer_lease_id": _WRITER_LEASE_ID,
            "expected_revision": 3,
        },
    }
    source_reply: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "ok": True,
        "result": {"found": False},
    }
    client = (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/writer_lease.get"): (200, source_reply)}, on_match=None
        )
        .build_client()
    )
    with client:
        response = client.post("/forges/writer-leases/get", json=request_body)

    assert response.status_code == 200
    assert response.json() == source_reply


def test_writer_lease_get_rejects_source_identity_mismatches() -> None:
    request_body: dict[str, JsonValue] = {
        "forge_api": 1,
        "request_id": _REQUEST_ID,
        "op": "writer_lease.get",
        "payload": {
            "scope": _SCOPE,
            "writer_lease_id": _WRITER_LEASE_ID,
            "expected_revision": 3,
        },
    }
    projection: dict[str, JsonValue] = {
        "found": True,
        "scope": _SCOPE,
        "writer_lease_id": _WRITER_LEASE_ID,
        "workspace_id": _WORKSPACE_ID,
        "activity_id": _ACTIVITY_ID,
        "owner_activity_id": _ACTIVITY_ID,
        "agent_id": _AGENT_ID,
        "session_id": _SESSION_ID,
        "owner_session_id": _SESSION_ID,
        "revision": 3,
        "state": "active",
        "observed_at_ms": 200,
        "status": "active",
        "blocking_reason": None,
        "recovery_action": "none",
        "acquired_at_ms": 100,
        "updated_at_ms": 150,
        "lease_until_ms": 500,
        "scopes": [],
        "total_scope_count": 0,
        "scope_offset": 0,
        "next_scope_offset": None,
        "scope_page_limit": 16,
    }
    mismatches: dict[str, dict[str, JsonValue]] = {
        "writer lease id": {"writer_lease_id": _OTHER_ID},
        "workspace scope": {
            "scope": {
                "workspace_id": _OTHER_ID,
                "workspace_revision": 4,
                "locator": _SCOPE["locator"],
            }
        },
        "lease revision": {"revision": 4},
        "owner activity alias": {"owner_activity_id": _OTHER_ID},
        "owner session alias": {"owner_session_id": _OTHER_ID},
    }

    for mismatch in mismatches.values():
        source_projection = {**projection, **mismatch}
        source_reply: dict[str, JsonValue] = {
            "forge_api": 1,
            "request_id": _REQUEST_ID,
            "ok": True,
            "result": source_projection,
        }
        client = (
            GatewayTestClientBuilder()
            .with_route_table(
                {("POST", "/api/v1/commands/writer_lease.get"): (200, source_reply)}, on_match=None
            )
            .build_client()
        )
        with client:
            response = client.post("/forges/writer-leases/get", json=request_body)

        assert response.status_code == 502
        assert response.json()["code"] == "forge_invalid_payload"


def test_writer_lease_get_requires_a_positive_revision_before_source_call() -> None:
    forwarded_paths: list[str] = []
    client = (
        GatewayTestClientBuilder()
        .with_route_table(
            {("POST", "/api/v1/commands/writer_lease.get"): (200, {})},
            on_match=lambda request: forwarded_paths.append(request.url.path),
        )
        .build_client()
    )
    with client:
        response = client.post(
            "/forges/writer-leases/get",
            json={
                "forge_api": 1,
                "request_id": _REQUEST_ID,
                "op": "writer_lease.get",
                "payload": {
                    "scope": _SCOPE,
                    "writer_lease_id": _WRITER_LEASE_ID,
                    "expected_revision": 0,
                },
            },
        )

    assert response.status_code == 422
    assert forwarded_paths == []
