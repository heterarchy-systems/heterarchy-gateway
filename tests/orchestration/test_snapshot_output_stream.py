"""ASGI and unit contracts for execution-snapshot catch-up + tail SSE streaming."""

import asyncio
from collections.abc import AsyncIterator, Callable
from urllib.parse import urlencode
from uuid import UUID

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.bootstrap import SharedProvider, create_app
from app.orchestration.realtime import snapshot_output_sse
from app.orchestration.realtime.snapshot_output_relay import SnapshotOutputRelay
from app.shared.ingredient_element.orchestration.autonomy_enums import LaunchLedgerStatusEnum
from app.shared.sse.sse_streaming import SSE_KEEPALIVE_BYTES
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
    RouteResponseTable,
)

_WORKSPACE_ID = "10000000-0000-7000-8000-000000000001"
_OTHER_WORKSPACE_ID = "10000000-0000-7000-8000-000000000099"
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


def _attempt_query(*, from_offset: int | None = None, attempt: int = 0) -> dict[str, str]:
    params = {
        "goalId": _GOAL_ID,
        "dagRevision": "2",
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": str(attempt),
    }
    if from_offset is not None:
        params["fromOffset"] = str(from_offset)
    return params


def _snapshot_record(
    *,
    snapshot_id: str = _SNAPSHOT_ID,
    workspace_id: str = _WORKSPACE_ID,
    status: str = "SPAWNED",
    exit_code: int | None = None,
    attempt: int = 0,
) -> JsonValue:
    ownership: JsonValue = (
        {"pid": 4242, "pgid": 4242, "startTime": "1700", "bootId": "boot-1"}
        if status in {"SPAWNED", "UNKNOWN"}
        else None
    )
    state: JsonValue = {
        "status": status,
        "ownership": ownership,
        "exitCode": (0 if exit_code is None else exit_code) if status == "EXITED" else None,
        "unknownReason": "EXECUTION_TIMED_OUT" if status == "UNKNOWN" else None,
        "observedAtMs": None if status == "PREPARED" else 2100,
    }
    return {
        "workspaceId": workspace_id,
        "goalId": _GOAL_ID,
        "dagRevision": 2,
        "nodeId": _NODE_ID,
        "assignmentId": _ASSIGNMENT_ID,
        "attempt": attempt,
        "record": {
            "snapshotId": snapshot_id,
            "workspaceId": workspace_id,
            "goalId": _GOAL_ID,
            "dagRevision": 2,
            "nodeId": _NODE_ID,
            "assignmentId": _ASSIGNMENT_ID,
            "attempt": attempt,
            "state": state,
            "revision": 2,
            "updatedAtMs": 2100,
        },
    }


def _parse_sse_events(*, raw_text: str) -> list[tuple[str, JsonValue]]:
    events: list[tuple[str, JsonValue]] = []
    blocks = [block for block in raw_text.split("\n\n") if block.strip()]
    for block in blocks:
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :].strip()
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        if not event_name or not data_lines:
            raise AssertionError(f"Malformed SSE frame: {block!r}")
        payload = decode_json("\n".join(data_lines).encode())
        events.append((event_name, payload))
    return events


def _build_sync_client(
    *,
    routes: RouteResponseTable,
    on_match: Callable[[httpx.Request], None] | None = None,
) -> TestClient:
    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": "Bearer caller-token"})
    return client


class _LocalMockHttpProvider(Provider):
    def __init__(self, *, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        super().__init__()
        self._handler = handler

    @provide(scope=Scope.APP)
    async def provide_client(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handler),
            timeout=httpx.Timeout(5.0),
        ) as client:
            yield client


def test_output_stream_query_validation_rejects_invalid_and_unknown_params() -> None:
    client = _build_sync_client(routes={})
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
            }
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
        }
    )
    with client:
        response = client.get(_STREAM_PATH, params=_attempt_query(from_offset=2))
    assert response.status_code == 502
    assert response.json()["code"] == "execution_output_unavailable"


def test_output_stream_live_catchup_delta_utf8_offset_and_completion() -> None:
    async def scenario() -> None:
        settings = GatewaySettingsBuilder().build()

        def handler(request: httpx.Request) -> httpx.Response:
            if (request.method, request.url.path) == ("GET", _UPSTREAM_SNAPSHOT_PATH):
                attempt = int(request.url.params.get("attempt", "0"))
                snap_id = _SNAPSHOT_ID if attempt == 0 else _OTHER_SNAPSHOT_ID
                return httpx.Response(
                    200,
                    json=_snapshot_record(snapshot_id=snap_id, status="SPAWNED", attempt=attempt),
                    request=request,
                )
            return httpx.Response(404, json={"detail": "not found"}, request=request)

        container = make_async_container(
            SharedProvider(settings),
            _LocalMockHttpProvider(handler=handler),
            FastapiProvider(),
        )
        app: FastAPI = create_app(settings, container=container)
        try:
            relay = await container.get(SnapshotOutputRelay)
            ws_uuid = UUID(_WORKSPACE_ID)
            snap_uuid = UUID(_SNAPSHOT_ID)
            other_ws_uuid = UUID(_OTHER_WORKSPACE_ID)

            relay.begin_stream(workspace_id=ws_uuid, snapshot_id=snap_uuid)
            # 6-byte ASCII + 6-byte Korean prefix ("hello-" + "안녕") -> 12 bytes total.
            first_offset = relay.append_chunk(
                workspace_id=ws_uuid,
                snapshot_id=snap_uuid,
                chunk="hello-안녕",
            )
            assert first_offset == len("hello-안녕".encode())
            # Confirm workspace isolation: writing to another workspace does not leak.
            relay.begin_stream(workspace_id=other_ws_uuid, snapshot_id=snap_uuid)
            relay.append_chunk(
                workspace_id=other_ws_uuid,
                snapshot_id=snap_uuid,
                chunk="foreign-secret",
            )

            prefix_arrived = asyncio.Event()
            response_headers: dict[str, str] = {}
            response_status = 0
            raw_chunks: list[bytes] = []
            close_disconnect = asyncio.Event()

            async def receive() -> dict[str, str]:
                await close_disconnect.wait()
                return {"type": "http.disconnect"}

            async def send(
                message: dict[str, int | str | bytes | list[tuple[bytes, bytes]]],
            ) -> None:
                nonlocal response_status
                msg_type = message["type"]
                if msg_type == "http.response.start":
                    raw_status = message["status"]
                    assert isinstance(raw_status, int)
                    response_status = raw_status
                    raw_headers = message["headers"]
                    assert isinstance(raw_headers, list)
                    for key_bytes, value_bytes in raw_headers:
                        response_headers[key_bytes.decode("latin1").lower()] = value_bytes.decode(
                            "latin1"
                        )
                    return
                if msg_type == "http.response.body":
                    body = message.get("body", b"")
                    assert isinstance(body, bytes)
                    if body:
                        raw_chunks.append(body)
                        if b"event: snapshot_prefix" in body:
                            prefix_arrived.set()

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": _STREAM_PATH,
                "raw_path": _STREAM_PATH.encode(),
                "query_string": urlencode(_attempt_query(from_offset=7)).encode(),
                "headers": [(b"authorization", b"Bearer caller-token")],
                "server": ("127.0.0.1", 7979),
                "client": ("127.0.0.1", 12345),
            }

            server_task = asyncio.create_task(app(scope, receive, send))
            await asyncio.wait_for(prefix_arrived.wait(), timeout=2.0)

            assert response_status == 200
            assert response_headers["cache-control"] == "no-cache"
            assert response_headers["x-accel-buffering"] == "no"
            assert response_headers["content-type"].startswith("text/event-stream")

            second_offset = relay.append_chunk(
                workspace_id=ws_uuid,
                snapshot_id=snap_uuid,
                chunk="tail-1\n",
            )
            assert second_offset == first_offset + len(b"tail-1\n")
            relay.complete_stream(
                workspace_id=ws_uuid,
                snapshot_id=snap_uuid,
                status=LaunchLedgerStatusEnum.EXITED,
                exit_code=0,
            )

            await asyncio.wait_for(server_task, timeout=2.0)
            received_frames = _parse_sse_events(raw_text=b"".join(raw_chunks).decode())

            assert [name for name, _ in received_frames] == [
                "snapshot_prefix",
                "delta",
                "completed",
            ]
            assert received_frames[0][1] == {
                "snapshotId": _SNAPSHOT_ID,
                "workspaceId": _WORKSPACE_ID,
                "offset": first_offset,
                "text": "녕",
                "status": "SPAWNED",
            }
            assert received_frames[1][1] == {
                "snapshotId": _SNAPSHOT_ID,
                "offset": second_offset,
                "chunk": "tail-1\n",
            }
            assert received_frames[2][1] == {
                "snapshotId": _SNAPSHOT_ID,
                "totalBytes": second_offset,
                "status": "EXITED",
                "exitCode": 0,
            }

            # Verify client disconnect detaches subscriber cleanly without hanging.
            other_snap = UUID(_OTHER_SNAPSHOT_ID)
            relay.begin_stream(workspace_id=ws_uuid, snapshot_id=other_snap)
            disconnect_prefix_arrived = asyncio.Event()
            disconnect_signal = asyncio.Event()

            async def disconnect_receive() -> dict[str, str]:
                await disconnect_signal.wait()
                return {"type": "http.disconnect"}

            async def disconnect_send(
                message: dict[str, int | str | bytes | list[tuple[bytes, bytes]]],
            ) -> None:
                if message["type"] == "http.response.body":
                    body = message.get("body", b"")
                    assert isinstance(body, bytes)
                    if b"event: snapshot_prefix" in body:
                        disconnect_prefix_arrived.set()

            disconnect_path = (
                f"/orchestrations/workspaces/{_WORKSPACE_ID}"
                f"/execution-snapshots/{_OTHER_SNAPSHOT_ID}/output-stream"
            )
            disconnect_scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": disconnect_path,
                "raw_path": disconnect_path.encode(),
                "query_string": urlencode(_attempt_query(attempt=1)).encode(),
                "headers": [(b"authorization", b"Bearer caller-token")],
                "server": ("127.0.0.1", 7979),
                "client": ("127.0.0.1", 12345),
            }
            disconnect_task = asyncio.create_task(
                app(disconnect_scope, disconnect_receive, disconnect_send)
            )
            await asyncio.wait_for(disconnect_prefix_arrived.wait(), timeout=2.0)
            disconnect_signal.set()
            await asyncio.wait_for(disconnect_task, timeout=2.0)
        finally:
            await container.close()

    asyncio.run(scenario())


def test_snapshot_output_relay_bounds_chunking_eviction_and_slow_subscriber_detach() -> None:
    async def scenario() -> None:
        ws_uuid = UUID(_WORKSPACE_ID)
        snap_uuid = UUID(_SNAPSHOT_ID)
        relay = SnapshotOutputRelay(max_streams=2, max_buffer_bytes=20)
        relay.begin_stream(workspace_id=ws_uuid, snapshot_id=snap_uuid)

        # Oversized live chunk (>12 KiB) must be split into <= 12 KiB delta chunks.
        large_text = "x" * 20_000
        catchup_live = relay.open_subscription(
            workspace_id=ws_uuid,
            snapshot_id=snap_uuid,
            from_offset=0,
            loop=asyncio.get_running_loop(),
            allow_tail=True,
        )
        subscription = catchup_live.subscription
        assert subscription is not None

        total = relay.append_chunk(workspace_id=ws_uuid, snapshot_id=snap_uuid, chunk=large_text)
        assert total == 20_000
        queued_deltas = [subscription.queue.get_nowait(), subscription.queue.get_nowait()]
        assert subscription.queue.empty()
        assert "".join(item.chunk for item in queued_deltas) == large_text
        assert queued_deltas[-1].offset == 20_000
        assert len(queued_deltas[0].chunk.encode("utf-8")) <= 12_288

        # Retention buffer keeps only latest chunks fitting max_buffer_bytes, preserving offset.
        trimmed = relay.open_subscription(
            workspace_id=ws_uuid,
            snapshot_id=snap_uuid,
            from_offset=0,
            loop=asyncio.get_running_loop(),
            allow_tail=False,
        )
        assert trimmed.offset == 20_000
        assert len(trimmed.text.encode("utf-8")) <= 20

        # Overflowing queue (> 64 events) marks slow subscriber dropped without blocking producer.
        for index in range(80):
            relay.append_chunk(workspace_id=ws_uuid, snapshot_id=snap_uuid, chunk=f"{index}\n")
        assert subscription.dropped is True
        assert subscription.overflow_event.is_set()
        relay.close_subscription(subscription=subscription)

        # LRU eviction retains only max_streams entries.
        other_a = UUID("50000000-0000-7000-8000-000000000010")
        other_b = UUID("50000000-0000-7000-8000-000000000011")
        relay.begin_stream(workspace_id=ws_uuid, snapshot_id=other_a)
        relay.append_chunk(workspace_id=ws_uuid, snapshot_id=other_a, chunk="a")
        relay.begin_stream(workspace_id=ws_uuid, snapshot_id=other_b)
        relay.append_chunk(workspace_id=ws_uuid, snapshot_id=other_b, chunk="b")
        evicted = relay.open_subscription(
            workspace_id=ws_uuid,
            snapshot_id=snap_uuid,
            from_offset=0,
            loop=asyncio.get_running_loop(),
            allow_tail=False,
        )
        assert evicted.offset == 0
        assert evicted.text == ""

    asyncio.run(scenario())


def test_diagnostics_contract_validates_all_snapshot_output_sse_events() -> None:
    client = GatewayTestClientBuilder().build_client()
    payloads: dict[str, JsonValue] = {
        "snapshot_prefix": {
            "snapshotId": _SNAPSHOT_ID,
            "workspaceId": _WORKSPACE_ID,
            "offset": 128,
            "text": "booting...\n",
            "status": "SPAWNED",
        },
        "delta": {
            "snapshotId": _SNAPSHOT_ID,
            "offset": 144,
            "chunk": "running task\n",
        },
        "completed": {
            "snapshotId": _SNAPSHOT_ID,
            "totalBytes": 144,
            "status": "EXITED",
            "exitCode": 0,
        },
    }

    with client:
        for payload in payloads.values():
            response = client.post(
                "/diagnostics/contracts/orchestration.execution_snapshot_output_stream/validate",
                json={"value": payload},
            )
            assert response.status_code == 200
            assert response.json()["valid"] is True


def test_snapshot_output_relay_emits_keepalive_and_joins_wait_tasks_on_asgi_23_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle relay streams must emit SSE keepalives and join internal wait tasks on disconnect."""
    monkeypatch.setattr(snapshot_output_sse, "_RELAY_HEARTBEAT_SECONDS", 0.02)

    async def scenario() -> None:
        settings = GatewaySettingsBuilder().build()

        def handler(request: httpx.Request) -> httpx.Response:
            if (request.method, request.url.path) == ("GET", _UPSTREAM_SNAPSHOT_PATH):
                return httpx.Response(
                    200,
                    json=_snapshot_record(snapshot_id=_SNAPSHOT_ID, status="SPAWNED"),
                    request=request,
                )
            return httpx.Response(404, json={"detail": "not found"}, request=request)

        container = make_async_container(
            SharedProvider(settings=settings),
            _LocalMockHttpProvider(handler=handler),
            FastapiProvider(),
        )
        app: FastAPI = create_app(settings=settings, container=container)
        try:
            relay = await container.get(SnapshotOutputRelay)
            ws_uuid = UUID(_WORKSPACE_ID)
            snap_uuid = UUID(_SNAPSHOT_ID)
            relay.begin_stream(workspace_id=ws_uuid, snapshot_id=snap_uuid)

            keepalive_seen = asyncio.Event()
            disconnect_signal = asyncio.Event()
            seen_chunks: list[bytes] = []

            async def receive() -> dict[str, str]:
                await disconnect_signal.wait()
                return {"type": "http.disconnect"}

            async def send(
                message: dict[str, int | str | bytes | list[tuple[bytes, bytes]]],
            ) -> None:
                if message["type"] == "http.response.body":
                    body = message.get("body", b"")
                    assert isinstance(body, bytes)
                    if body:
                        seen_chunks.append(body)
                        if body == SSE_KEEPALIVE_BYTES:
                            keepalive_seen.set()

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": _STREAM_PATH,
                "raw_path": _STREAM_PATH.encode(),
                "query_string": urlencode(_attempt_query()).encode(),
                "headers": [(b"authorization", b"Bearer caller-token")],
                "server": ("127.0.0.1", 7979),
                "client": ("127.0.0.1", 12345),
            }
            baseline_tasks = set(asyncio.all_tasks())
            server_task = asyncio.create_task(app(scope, receive, send))
            await asyncio.wait_for(keepalive_seen.wait(), timeout=2.0)
            disconnect_signal.set()
            await asyncio.wait_for(server_task, timeout=2.0)

            leaked = [
                task
                for task in asyncio.all_tasks()
                if task not in baseline_tasks and task is not server_task and not task.done()
            ]
            assert leaked == []
            assert SSE_KEEPALIVE_BYTES in seen_chunks
            entry = relay._buffers.get((ws_uuid, snap_uuid))
            assert entry is not None
            assert entry.subscribers == []
        finally:
            await container.close()

    asyncio.run(scenario())
