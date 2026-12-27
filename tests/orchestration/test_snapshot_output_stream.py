"""ASGI and unit contracts for execution-snapshot catch-up + tail SSE streaming."""

from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient
from pydantic import JsonValue

from tests.shared.discussion_test_builder import parse_sse_events as _parse_sse_events
from tests.shared.gateway_test_builder import (
    GatewayTestClientBuilder,
    RouteResponseTable,
)

_WORKSPACE_ID = "10000000-0000-7000-8000-000000000001"
_GOAL_ID = "20000000-0000-7000-8000-000000000002"
_NODE_ID = "30000000-0000-7000-8000-000000000003"
_ASSIGNMENT_ID = "40000000-0000-7000-8000-000000000004"
_SNAPSHOT_ID = "50000000-0000-7000-8000-000000000005"
_OTHER_SNAPSHOT_ID = "50000000-0000-7000-8000-000000000006"
_STREAM_PATH = (
    f"/orchestrations/workspaces/{_WORKSPACE_ID}/execution-snapshots/{_SNAPSHOT_ID}/output-stream"
)
_UPSTREAM_SNAPSHOT_PATH = f"/internal/v1/workspaces/{_WORKSPACE_ID}/execution-snapshots"
_UPSTREAM_OUTPUT_PATH = f"{_UPSTREAM_SNAPSHOT_PATH}/{_SNAPSHOT_ID}/output"


def _attempt_query(
    *,
    from_offset: int | None = None,
) -> dict[str, str]:
    params = {
        "goalId": _GOAL_ID,
        "dagRevision": "2",
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": "0",
    }
    if from_offset is not None:
        params["fromOffset"] = str(from_offset)
    return params


def _snapshot_record(
    *,
    snapshot_id: str = _SNAPSHOT_ID,
    status: str = "SPAWNED",
    exit_code: int | None = None,
) -> JsonValue:
    ownership: JsonValue = (
        {"pid": 4242, "pgid": 4242, "startTime": "1700", "bootId": "boot-1"}
        if status in {"SPAWNED", "UNKNOWN"}
        else None
    )
    state: JsonValue = {
        "status": status,
        "ownership": ownership,
        "exitCode": exit_code,
        "unknownReason": "EXECUTION_TIMED_OUT" if status == "UNKNOWN" else None,
        "observedAtMs": None if status == "PREPARED" else 2100,
    }
    return {
        "workspaceId": _WORKSPACE_ID,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": 0,
        "record": {
            "snapshotId": snapshot_id,
            "workspaceId": _WORKSPACE_ID,
            "goalId": _GOAL_ID,
            "dagRevision": 2,
            "nodeId": _NODE_ID,
            "assignmentId": _ASSIGNMENT_ID,
            "attempt": 0,
            "state": state,
            "revision": 2,
            "updatedAtMs": 2100,
        },
    }


def _build_sync_client(
    *,
    routes: RouteResponseTable,
    on_match: Callable[[httpx.Request], None] | None,
) -> TestClient:
    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": "Bearer caller-token"})
    return client


def test_output_stream_query_validation_rejects_invalid_and_unknown_params() -> None:
    client = _build_sync_client(routes={}, on_match=None)
    base_params = _attempt_query()
    cases: dict[str, dict[str, str]] = {
        "missing_attempt_keys": {"fromOffset": "0"},
        "negative_from_offset": {**base_params, "fromOffset": "-1"},
        "unknown_query_param": {**base_params, "extra": "value"},
    }

    with client:
        for params in cases.values():
            response = client.get(_STREAM_PATH, params=params)
            assert response.status_code == 422

        duplicate_response = client.get(
            f"{_STREAM_PATH}?goalId={_GOAL_ID}&goalId={_GOAL_ID}"
            f"&dagRevision=2&nodeId={_NODE_ID}&assignmentId={_ASSIGNMENT_ID}&attempt=0"
        )
        assert duplicate_response.status_code == 422


def test_output_stream_propagates_upstream_errors_and_mismatched_snapshot_404() -> None:
    observed_requests: list[httpx.Request] = []

    def record_request(request: httpx.Request) -> None:
        observed_requests.append(request)

    upstream_error_cases: dict[str, tuple[int, JsonValue]] = {
        "unauthorized": (
            401,
            {"code": "UNAUTHORIZED", "message": "Invalid bearer token", "retryable": False},
        ),
        "forbidden": (
            403,
            {"code": "WORKSPACE_FORBIDDEN", "message": "Workspace denied", "retryable": False},
        ),
        "upstream_not_found": (
            404,
            {"code": "NOT_FOUND", "message": "Missing execution snapshot", "retryable": False},
        ),
        "null_record": (
            200,
            {
                "workspaceId": _WORKSPACE_ID,
                "goalId": _GOAL_ID,
                "dagRevision": 2,
                "nodeId": _NODE_ID,
                "assignmentId": _ASSIGNMENT_ID,
                "attempt": 0,
                "record": None,
            },
        ),
        "snapshot_id_mismatch": (
            200,
            _snapshot_record(snapshot_id=_OTHER_SNAPSHOT_ID),
        ),
    }

    expected_status = {
        "unauthorized": 401,
        "forbidden": 403,
        "upstream_not_found": 404,
        "null_record": 404,
        "snapshot_id_mismatch": 404,
    }

    for name, route_reply in upstream_error_cases.items():
        observed_requests.clear()
        client = _build_sync_client(
            routes={("GET", _UPSTREAM_SNAPSHOT_PATH): route_reply},
            on_match=record_request,
        )
        with client:
            response = client.get(
                _STREAM_PATH,
                params=_attempt_query(from_offset=12),
                headers={"Authorization": "Bearer caller-token"},
            )
        assert response.status_code == expected_status[name]
        assert len(observed_requests) == 1
        assert observed_requests[0].headers["authorization"] == "Bearer caller-token"
        assert "fromOffset" not in observed_requests[0].url.params
        if name in {"null_record", "snapshot_id_mismatch"}:
            assert response.json()["code"] == "execution_snapshot_not_found"


def test_output_stream_rejects_readbacks_outside_the_requested_attempt() -> None:
    """Refuse to stream when the readback or its record breaks the attempt key or its types."""
    source = _snapshot_record()
    assert isinstance(source, dict)
    record = source["record"]
    assert isinstance(record, dict)
    cases: dict[str, JsonValue] = {}
    mismatched_fields: dict[str, JsonValue] = {
        "workspaceId": _OTHER_SNAPSHOT_ID,
        "goalId": _OTHER_SNAPSHOT_ID,
        "dagRevision": 3,
        "nodeId": _OTHER_SNAPSHOT_ID,
        "assignmentId": _OTHER_SNAPSHOT_ID,
        "attempt": 1,
    }
    for field, value in mismatched_fields.items():
        cases[f"outer_{field}"] = {**source, field: value}
        cases[f"record_{field}"] = {**source, "record": {**record, field: value}}
    invalid_records: dict[str, tuple[str, JsonValue]] = {
        "nil_snapshot": ("snapshotId", "00000000-0000-0000-0000-000000000000"),
        "zero_revision": ("revision", 0),
        "overflow_revision": ("revision", 2**64),
        "boolean_revision": ("revision", True),
        "text_revision": ("revision", "2"),
    }
    for name, (field, value) in invalid_records.items():
        cases[name] = {**source, "record": {**record, field: value}}
    cases["float_dag_revision"] = {**source, "dagRevision": 2.0}
    cases["boolean_attempt"] = {**source, "attempt": False}

    for name, payload in cases.items():
        observed: list[httpx.Request] = []
        with _build_sync_client(
            routes={("GET", _UPSTREAM_SNAPSHOT_PATH): (200, payload)},
            on_match=observed.append,
        ) as client:
            response = client.get(_STREAM_PATH, params=_attempt_query())
        assert response.status_code == 502, name
        assert response.json()["code"] == "orchestration_invalid_payload", name
        assert [dict(request.url.params) for request in observed] == [_attempt_query()], name


def test_legacy_snapshot_output_only_emits_completion_for_terminal_attempts() -> None:
    cases: dict[str, tuple[str, int | None]] = {
        "exited": ("EXITED", 7),
        "unknown": ("UNKNOWN", None),
        "prepared_no_producer": ("PREPARED", None),
    }

    for status_name, exit_code in cases.values():
        client = _build_sync_client(
            routes={
                ("GET", _UPSTREAM_SNAPSHOT_PATH): (
                    200,
                    _snapshot_record(status=status_name, exit_code=exit_code),
                )
            },
            on_match=None,
        )
        with client:
            response = client.get(_STREAM_PATH, params=_attempt_query())
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"

        frames = _parse_sse_events(raw_text=response.text)
        is_terminal = status_name in {"EXITED", "UNKNOWN"}
        expected_events = ["snapshot_prefix", "completed"] if is_terminal else ["snapshot_prefix"]
        assert [event for event, _ in frames] == expected_events
        prefix_payload = frames[0][1]
        assert prefix_payload == {
            "snapshotId": _SNAPSHOT_ID,
            "workspaceId": _WORKSPACE_ID,
            "offset": 0,
            "text": "",
            "status": status_name,
        }
        if is_terminal:
            assert frames[1][1] == {
                "snapshotId": _SNAPSHOT_ID,
                "totalBytes": 0,
                "status": status_name,
                "exitCode": exit_code,
            }


def test_source_output_stream_replays_utf8_ranges_and_real_terminal_state() -> None:
    requested_offsets: list[str] = []
    first = "[THINKING:codex] 비교 중\n"
    second = "[RESPONSE:codex] 실제 결과\n"
    start = 9
    midpoint = start + len(first.encode("utf-8"))
    end = midpoint + len(second.encode("utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer caller-token"
        if request.url.path == _UPSTREAM_SNAPSHOT_PATH:
            return httpx.Response(200, json=_snapshot_record(status="EXITED", exit_code=0))
        assert request.url.path == _UPSTREAM_OUTPUT_PATH
        offset = request.url.params["fromOffset"]
        assert request.url.params["assignmentId"] == _ASSIGNMENT_ID
        requested_offsets.append(offset)
        if offset == str(start):
            left, right, text, closed = start, midpoint, first, False
        else:
            assert offset == str(midpoint)
            left, right, text, closed = midpoint, end, second, True
        return httpx.Response(
            200,
            json={
                "snapshotId": _SNAPSHOT_ID,
                "startOffset": left,
                "offset": right,
                "text": text,
                "closed": closed,
                "truncated": False,
                "diagnosticText": "diagnostic stays on the source",
                "diagnosticTruncated": False,
            },
        )

    client = GatewayTestClientBuilder().with_handler(handler).build_client()
    with client:
        response = client.get(
            _STREAM_PATH,
            params=_attempt_query(from_offset=start),
            headers={"Authorization": "Bearer caller-token"},
        )
    assert response.status_code == 200
    assert requested_offsets == [str(start), str(midpoint)]
    assert _parse_sse_events(raw_text=response.text) == [
        (
            "snapshot_prefix",
            {
                "snapshotId": _SNAPSHOT_ID,
                "workspaceId": _WORKSPACE_ID,
                "offset": midpoint,
                "text": first,
                "status": "EXITED",
            },
        ),
        ("delta", {"snapshotId": _SNAPSHOT_ID, "offset": end, "chunk": second}),
        (
            "completed",
            {"snapshotId": _SNAPSHOT_ID, "totalBytes": end, "status": "EXITED", "exitCode": 0},
        ),
    ]


def test_source_output_stream_rejects_range_mismatch_before_streaming() -> None:
    client = _build_sync_client(
        routes={
            ("GET", _UPSTREAM_SNAPSHOT_PATH): (200, _snapshot_record()),
            ("GET", _UPSTREAM_OUTPUT_PATH): (
                200,
                {
                    "snapshotId": _SNAPSHOT_ID,
                    "startOffset": 3,
                    "offset": 4,
                    "text": "x",
                    "closed": False,
                    "truncated": False,
                    "diagnosticText": "",
                    "diagnosticTruncated": False,
                },
            ),
        },
        on_match=None,
    )
    with client:
        response = client.get(_STREAM_PATH, params=_attempt_query(from_offset=2))
    assert response.status_code == 502
    assert response.json()["code"] == "execution_output_unavailable"
