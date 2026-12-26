"""Direct ASGI send/receive driver for mid-stream disconnect and task-ownership tests."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

from fastapi import FastAPI

from app.shared.types.base_types import JsonObject

type AsgiHeaderPair = tuple[bytes, bytes]
type AsgiHeaders = list[AsgiHeaderPair]
type AsgiVersionMap = dict[str, str]
type AsgiAddress = tuple[str, int]
type AsgiScopeValue = str | bytes | int | bool | AsgiHeaders | AsgiVersionMap | AsgiAddress | None
type AsgiScope = dict[str, AsgiScopeValue]
type AsgiMessageValue = str | int | bool | bytes | AsgiHeaders
type AsgiMessage = dict[str, AsgiMessageValue]


@dataclass(frozen=True, slots=True, kw_only=True)
class AsgiStreamRunResult:
    """Observed response frames, disconnect injection, and request-owned task leaks."""

    status_code: int | None
    headers: tuple[tuple[str, str], ...]
    body_chunks: tuple[bytes, ...]
    disconnect_injected: bool
    remaining_request_tasks: tuple[str, ...]


def _build_http_scope(
    *,
    method: str,
    path: str,
    query_string: str,
    headers: tuple[tuple[str, str], ...],
) -> AsgiScope:
    """Build an ASGI 3.0 / spec 2.3 HTTP scope bound to local loopback."""
    encoded_headers: AsgiHeaders = [
        (name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers
    ]
    if not any(name == b"host" for name, _value in encoded_headers):
        encoded_headers.insert(0, (b"host", b"127.0.0.1:7979"))
    scope: AsgiScope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "root_path": "",
        "headers": encoded_headers,
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 7979),
    }
    return scope


def _decode_response_headers(raw_headers: AsgiMessageValue | None) -> tuple[tuple[str, str], ...]:
    """Decode raw ASGI response header byte pairs into lower-cased string tuples."""
    if not isinstance(raw_headers, list):
        return ()
    decoded: list[tuple[str, str]] = []
    for pair in raw_headers:
        name_bytes, value_bytes = pair
        decoded.append((name_bytes.decode("latin-1").lower(), value_bytes.decode("latin-1")))
    return tuple(decoded)


async def drive_asgi_stream_request(
    *,
    app: FastAPI,
    method: str,
    path: str,
    json_body: JsonObject | None,
    query_string: str = "",
    headers: tuple[tuple[str, str], ...] = (),
    disconnect_after_body_chunks: int | None,
    disconnect_event: asyncio.Event | None,
    request_timeout_seconds: float = 5.0,
) -> AsgiStreamRunResult:
    """Execute one HTTP streaming request directly against an ASGI FastAPI app.

    Maintains real ``create_app`` + ``setup_dishka`` middleware and expects the caller
    to enter the application's real lifespan around calls. Injects ``http.disconnect``
    through ASGI ``receive`` either after ``disconnect_after_body_chunks`` non-empty
    body frames or when ``disconnect_event`` is set.
    """
    body_bytes = b""
    request_headers = list(headers)
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        request_headers.append(("content-type", "application/json"))
        request_headers.append(("content-length", str(len(body_bytes))))

    scope = _build_http_scope(
        method=method,
        path=path,
        query_string=query_string,
        headers=tuple(request_headers),
    )

    body_sent = False
    disconnect_injected = False
    trigger_disconnect = disconnect_event if disconnect_event is not None else asyncio.Event()
    response_status: int | None = None
    response_headers: tuple[tuple[str, str], ...] = ()
    body_chunks: list[bytes] = []

    async def receive() -> AsgiMessage:
        nonlocal body_sent, disconnect_injected
        if not body_sent:
            body_sent = True
            return {
                "type": "http.request",
                "body": body_bytes,
                "more_body": False,
            }
        await trigger_disconnect.wait()
        disconnect_injected = True
        return {"type": "http.disconnect"}

    async def send(message: AsgiMessage) -> None:
        nonlocal response_status, response_headers
        message_type = message.get("type")
        if message_type == "http.response.start":
            raw_status = message.get("status")
            if isinstance(raw_status, int):
                response_status = raw_status
            response_headers = _decode_response_headers(message.get("headers"))
            return
        if message_type == "http.response.body":
            raw_body = message.get("body")
            if isinstance(raw_body, bytes) and raw_body:
                body_chunks.append(raw_body)
                if (
                    disconnect_after_body_chunks is not None
                    and len(body_chunks) >= disconnect_after_body_chunks
                ):
                    trigger_disconnect.set()

    baseline_tasks = set(asyncio.all_tasks())
    current_task = asyncio.current_task()
    request_task: asyncio.Task[None] = asyncio.create_task(
        app(scope, receive, send),
        name="asgi-driver-request",
    )
    try:
        await asyncio.wait_for(request_task, timeout=request_timeout_seconds)
    finally:
        if not request_task.done():
            request_task.cancel()
            try:
                await request_task
            except asyncio.CancelledError:
                pass
    await asyncio.sleep(0)

    remaining: list[str] = []
    for task in asyncio.all_tasks():
        if task is current_task or task is request_task or task.done():
            continue
        if task in baseline_tasks:
            continue
        # The app's own daemons (e.g. the schedule runner) also start tasks during the request.
        graph = asyncio.capture_call_graph(task)
        if graph is not None and any(w.future in baseline_tasks for w in graph.awaited_by):
            continue
        remaining.append(task.get_name())

    return AsgiStreamRunResult(
        status_code=response_status,
        headers=response_headers,
        body_chunks=tuple(body_chunks),
        disconnect_injected=disconnect_injected,
        remaining_request_tasks=tuple(sorted(remaining)),
    )
