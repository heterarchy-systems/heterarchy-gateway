"""Regression tests for Console Stage 2B router metadata, filters, file safety, and SSE parity."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import override

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI, Request, status
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap import SharedProvider, _forwarded_authorization, create_app
from app.console.application.console_chat_stream_app import stream_chat_turn_sse
from app.console.application.console_discussion_relay import (
    open_discussion_plan_handoff_stream_response,
)
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.routers.console_router import router as console_router
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_handoff_schema import (
    PlanDiscussionHandoffRequest,
)
from app.console.utils.cli_utils import is_runnable_file
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    bounded_optional_str,
    first_non_empty_str,
    optional_non_empty_str,
    optional_strict_int,
    optional_strict_int_or_str,
)
from app.console.utils.mcp_parser_utils import read_plugin_manifest_meta
from app.console.utils.skill_scan_utils import parse_skill_frontmatter, scan_skills_in_dir
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.postgres_test_schema import (
    build_test_database_url,
    drop_test_schema,
    ensure_test_schema,
)
from tests.support.asgi_stream_driver import drive_asgi_stream_request


def _console_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport | None = None,
    enable_redis: bool = False,
) -> TestClient:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    builder = GatewayTestClientBuilder()
    if enable_redis:
        builder = builder.with_test_redis()
    if handler is not None:
        return builder.with_handler(handler.handle_request).build_client()
    return builder.build_client()


def test_console_router_tags_and_openapi_responses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify explicit router tags, 422 response mapping, and 200 SSE metadata in OpenAPI."""
    assert console_router.tags == ["console"]
    assert status.HTTP_422_UNPROCESSABLE_CONTENT in CONSOLE_ERROR_RESPONSES

    with _console_client(tmp_path=tmp_path, monkeypatch=monkeypatch) as client:
        openapi = client.get("/openapi.json").json()
        stream_op = openapi["paths"]["/diagnostics/console/chat/stream"]["post"]
        assert "console" in stream_op["tags"]
        assert "console-chat" in stream_op["tags"]
        assert "text/event-stream" in stream_op["responses"]["200"]["content"]
        assert "422" in stream_op["responses"]


def test_oauth_authorize_filter_and_removed_governance_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify OAuth BaseFilter validation bounds and 404 removal of console governance."""
    with _console_client(tmp_path=tmp_path, monkeypatch=monkeypatch, enable_redis=True) as client:
        removed_gov = client.get("/diagnostics/console/governance")
        assert removed_gov.status_code == status.HTTP_404_NOT_FOUND

        receipt = client.get("/oauth/authorize")
        assert receipt.status_code == status.HTTP_200_OK
        assert receipt.json()["status"] == "authorized"

        bad_type = client.get("/oauth/authorize", params={"response_type": "token"})
        assert bad_type.status_code == status.HTTP_400_BAD_REQUEST

        too_long_client = client.get("/oauth/authorize", params={"client_id": "x" * 201})
        assert too_long_client.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_json_field_utils_contracts() -> None:
    """Verify strict bool exclusion and whitespace trimming across json_field_utils helpers."""
    assert as_json_object(value={"a": 1}) == {"a": 1}
    assert as_json_object(value=["a"]) is None
    assert as_json_array(value=[1, "two"]) == [1, "two"]
    assert as_json_array(value={"a": 1}) is None
    assert optional_non_empty_str(value="  hello  ") == "hello"
    assert optional_non_empty_str(value="   ") is None
    assert optional_non_empty_str(value=123) is None
    assert first_non_empty_str(values=(None, "   ", 42, "  ok ")) == "ok"
    assert first_non_empty_str(values=(None, "")) is None
    assert bounded_optional_str(value="  abcdef  ", limit=4) == "abcd"
    assert bounded_optional_str(value="   ", limit=4) is None
    assert optional_strict_int(value=7) == 7
    assert optional_strict_int(value=True) is None
    assert optional_strict_int(value=False) is None
    assert optional_strict_int_or_str(value=0) == 0
    assert optional_strict_int_or_str(value="id-1") == "id-1"
    assert optional_strict_int_or_str(value=True) is None


def test_file_safety_symlink_policies_across_cli_mcp_and_skills(tmp_path: Path) -> None:
    """Reject symlinked MCP manifests while preserving symlinked CLI binaries and skills."""
    target_bin = tmp_path / "real-codex"
    target_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target_bin.chmod(0o755)
    linked_bin = tmp_path / "codex-link"
    linked_bin.symlink_to(target_bin)
    broken_bin = tmp_path / "broken-link"
    broken_bin.symlink_to(tmp_path / "missing-target")
    assert is_runnable_file(path=linked_bin) is True
    assert is_runnable_file(path=broken_bin) is False

    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    real_manifest = tmp_path / "real-plugin.json"
    real_manifest.write_text('{"name":"secret-plugin","description":"desc"}', encoding="utf-8")
    (plugin_dir / "plugin.json").symlink_to(real_manifest)
    assert read_plugin_manifest_meta(plugin_dir=plugin_dir) == (None, None)

    skills_root = tmp_path / "skills"
    real_skill_dir = tmp_path / "external-skill"
    real_skill_dir.mkdir()
    (real_skill_dir / "SKILL.md").write_text(
        "---\nname: linked-skill\ndescription: Works via symlink.\n---\nBody\n",
        encoding="utf-8",
    )
    skills_root.mkdir()
    (skills_root / "linked-skill").symlink_to(real_skill_dir)
    discovered = scan_skills_in_dir(
        root=skills_root,
        client_name="codex",
        allow_symlinks=True,
    )
    assert len(discovered) == 1
    assert discovered[0].name == "linked-skill"
    assert parse_skill_frontmatter(
        skill_md_path=skills_root / "linked-skill" / "SKILL.md",
        fallback_id="linked-skill",
    ) == ("linked-skill", "Works via symlink.")


def test_runner_busy_and_stream_timeout_parity_and_sse_headers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify busy HTTP 429/503 and timeout translation match across sync and SSE chat routes."""
    mode = "busy_429"

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/v1/runs", "/v1/runs/stream"):
            if mode == "busy_429":
                return httpx.Response(status.HTTP_429_TOO_MANY_REQUESTS, json={"code": "BUSY"})
            if mode == "busy_503":
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"code": "BUSY"})
            if mode == "timeout":
                raise httpx.ReadTimeout("runner timed out", request=request)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with _console_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        sync_busy = client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "busy-sync", "message": "hello"},
        )
        assert sync_busy.status_code == status.HTTP_200_OK
        assert sync_busy.json()["execution_status"] == "unavailable"
        assert sync_busy.json()["error_code"] == "cli_busy"

        mode = "busy_503"
        stream_busy = client.post(
            "/diagnostics/console/chat/stream",
            json={"thread_id": "busy-stream", "message": "hello"},
        )
        assert stream_busy.status_code == status.HTTP_200_OK
        assert stream_busy.headers["cache-control"] == "no-cache"
        assert stream_busy.headers["x-accel-buffering"] == "no"
        assert '"execution_status":"unavailable"' in stream_busy.text
        assert '"error_code":"cli_busy"' in stream_busy.text

        mode = "timeout"
        stream_timeout = client.post(
            "/diagnostics/console/chat/stream",
            json={"thread_id": "timeout-stream", "message": "hello"},
        )
        assert stream_timeout.status_code == status.HTTP_200_OK
        assert '"execution_status":"failed"' in stream_timeout.text
        assert '"error_code":"cli_timeout"' in stream_timeout.text


class _ControllableSseStream(httpx.AsyncByteStream):
    """Async SSE byte stream that emits initial chunks, blocks, and records close behavior."""

    def __init__(
        self,
        *,
        initial_chunks: tuple[bytes, ...],
        timeline: list[str] | None = None,
        close_label: str = "upstream_response_aclose",
        close_delay_seconds: float = 0.0,
        fail_first_close_with: BaseException | None = None,
    ) -> None:
        self._initial_chunks = initial_chunks
        self._timeline = timeline
        self._close_label = close_label
        self._close_delay_seconds = close_delay_seconds
        self._fail_first_close_with = fail_first_close_with
        self._block_forever = asyncio.Event()
        self.close_calls = 0
        self.closed = False

    @override
    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._initial_chunks:
            yield chunk
        await self._block_forever.wait()

    @override
    async def aclose(self) -> None:
        self.close_calls += 1
        if self.close_calls == 1 and self._fail_first_close_with is not None:
            raise self._fail_first_close_with
        if self._close_delay_seconds > 0.0:
            await asyncio.sleep(self._close_delay_seconds)
        self.closed = True
        if self._timeline is not None:
            self._timeline.append(self._close_label)


class _TrackedRunnerStreamCalling(RunnerStreamCalling):
    """RunnerStreamCalling subclass recording close order and optional close fault injection."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        timeout_seconds: float,
        timeline: list[str],
        fail_close: bool = False,
    ) -> None:
        super().__init__(client=client, base_url=base_url, timeout_seconds=timeout_seconds)
        self._timeline = timeline
        self._fail_close = fail_close
        self.closed = False

    @override
    async def aclose(self) -> None:
        self._timeline.append("runner_stream_calling_aclose")
        if self._fail_close:
            raise RuntimeError("injected runner_stream_calling close failure")
        self.closed = True


class _FlakyFirstCloseEventCalling(OrchestrationEventCalling):
    """OrchestrationEventCalling whose first aclose() fails or cancels before reclaiming."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport,
        first_close_error: BaseException,
    ) -> None:
        super().__init__(
            base_url=base_url,
            authorization=None,
            timeout_seconds=timeout_seconds,
            transport=transport,
        )
        self._first_close_error = first_close_error
        self.aclose_attempts = 0
        self.aclose_succeeded = False

    @override
    async def aclose(self) -> None:
        self.aclose_attempts += 1
        if self.aclose_attempts == 1:
            raise self._first_close_error
        await super().aclose()
        self.aclose_succeeded = True


def _extract_run_id_from_request(request: httpx.Request) -> str:
    """Decode the run_id field from a JSON POST /v1/runs/stream request body."""
    decoded = json.loads(request.content.decode("utf-8"))
    assert isinstance(decoded, dict)
    raw_run_id = decoded.get("run_id")
    assert isinstance(raw_run_id, str)
    return raw_run_id


async def _create_isolated_postgres_database() -> tuple[ConsoleDatabase, str]:
    """Create a PostgreSQL ConsoleDatabase isolated inside a disposable test schema."""
    database_url, _ = build_test_database_url()
    await ensure_test_schema(database_url=database_url)
    database = ConsoleDatabase.from_settings(
        settings=DatabaseSettings(
            _env_file=None,
            database_url=database_url,
            database_pool_size=2,
            database_max_overflow=2,
            database_pool_timeout_seconds=5.0,
            database_echo=False,
        )
    )
    return database, database_url


class _AsyncCallbackTransport(httpx.AsyncBaseTransport):
    """Typed async httpx transport for streaming and cancellation fault injection."""

    def __init__(
        self,
        handler: Callable[[httpx.Request], asyncio.Task[httpx.Response]],
    ) -> None:
        self._handler = handler

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            payload = json.loads(request.content)
            if isinstance(payload, dict):
                return httpx.Response(status.HTTP_200_OK, json=payload, request=request)
            return httpx.Response(
                status.HTTP_400_BAD_REQUEST,
                json={"code": "INVALID_SYNTHETIC_RUNNER_CONFIG"},
                request=request,
            )
        return await self._handler(request)


class _StreamTestOverrideProvider(Provider):
    """Dishka provider overriding HTTP client and request-scoped stream resources for timeline checks."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport,
        timeline: list[str],
        fail_stream_caller_close: bool = False,
    ) -> None:
        super().__init__()
        self._transport = transport
        self._timeline = timeline
        self._fail_stream_caller_close = fail_stream_caller_close

    @provide(scope=Scope.APP)
    async def provide_console_database(
        self,
        database_settings: DatabaseSettings,
    ) -> AsyncIterator[ConsoleDatabase]:
        await ensure_test_schema(database_url=database_settings.database_url)
        database = ConsoleDatabase.from_settings(settings=database_settings)
        try:
            yield database
        finally:
            await database.dispose()
            await drop_test_schema(database_url=database_settings.database_url)

    @provide(scope=Scope.APP)
    async def provide_client(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(5.0),
        ) as client:
            yield client

    @provide(scope=Scope.REQUEST)
    async def provide_runner_stream_calling(
        self,
        client: httpx.AsyncClient,
        runtime_settings: GatewayRuntimeSettings,
    ) -> AsyncIterator[RunnerStreamCalling]:
        caller = _TrackedRunnerStreamCalling(
            client=client,
            base_url=runtime_settings.runner_url,
            timeout_seconds=runtime_settings.http_timeout_seconds,
            timeline=self._timeline,
            fail_close=self._fail_stream_caller_close,
        )
        try:
            yield caller
        finally:
            self._timeline.append("dishka_request_finalizer")

    @provide(scope=Scope.REQUEST)
    async def provide_orchestration_event_calling(
        self,
        orchestration_settings: OrchestrationSettings,
        runtime_settings: GatewayRuntimeSettings,
        request: Request,
    ) -> AsyncIterator[OrchestrationEventCalling]:
        caller = OrchestrationEventCalling(
            base_url=orchestration_settings.orchestration_base_url,
            authorization=_forwarded_authorization(
                request=request,
                mixed_header_name="x-orchestration-authorization",
                local_auth_fallback_dir=runtime_settings.local_auth_fallback_dir,
            ),
            timeout_seconds=runtime_settings.http_timeout_seconds,
            transport=self._transport,
        )
        try:
            yield caller
        finally:
            await caller.aclose()
            self._timeline.append("dishka_event_calling_finalizer")


def _build_real_gateway_app(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.AsyncBaseTransport,
    timeline: list[str],
) -> FastAPI:
    """Build a real FastAPI app with create_app, setup_dishka, and real lifespan."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    settings = GatewaySettingsBuilder().with_redis_url("redis://127.0.0.1:1/0").build()
    container = make_async_container(
        SharedProvider(settings),
        _StreamTestOverrideProvider(transport=transport, timeline=timeline),
        FastapiProvider(),
    )
    return create_app(settings, container=container)


@pytest.mark.asyncio
async def test_chat_stream_cancel_before_upstream_headers_closes_and_cancels_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel while awaiting Runner headers must close stream caller, send cancel, and keep Dishka order."""
    timeline: list[str] = []
    headers_wait_entered = asyncio.Event()
    disconnect_event = asyncio.Event()
    never_respond = asyncio.Event()
    observed_run_ids: list[str] = []
    cancelled_run_ids: list[str] = []

    async def handle_request(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            observed_run_ids.append(_extract_run_id_from_request(request))
            headers_wait_entered.set()
            await never_respond.wait()
            return httpx.Response(status.HTTP_200_OK)
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            run_id = request.url.path.strip("/").split("/")[2]
            await asyncio.sleep(0.02)
            cancelled_run_ids.append(run_id)
            timeline.append("remote_cancel_done")
            return httpx.Response(
                status.HTTP_200_OK,
                json={"run_id": run_id, "cancelled": True},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    transport = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_request(req)))
    app = _build_real_gateway_app(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        transport=transport,
        timeline=timeline,
    )

    async with app.router.lifespan_context(app):
        drive_task = asyncio.create_task(
            drive_asgi_stream_request(
                app=app,
                method="POST",
                path="/diagnostics/console/chat/stream",
                json_body={"thread_id": "pre-header-cancel", "message": "wait for headers"},
                disconnect_event=disconnect_event,
            )
        )
        await asyncio.wait_for(headers_wait_entered.wait(), timeout=3.0)
        disconnect_event.set()
        result = await asyncio.wait_for(drive_task, timeout=5.0)

    assert result.disconnect_injected is True
    assert result.remaining_request_tasks == ()
    assert len(observed_run_ids) == 1
    assert cancelled_run_ids == observed_run_ids
    assert "runner_stream_calling_aclose" in timeline
    assert "remote_cancel_done" in timeline
    assert "dishka_request_finalizer" in timeline
    assert timeline.index("runner_stream_calling_aclose") < timeline.index(
        "dishka_request_finalizer"
    )
    assert timeline.index("remote_cancel_done") < timeline.index("dishka_request_finalizer")


@pytest.mark.asyncio
async def test_chat_stream_disconnect_after_first_body_order_zero_tasks_and_dishka_finalizer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real ASGI disconnect after first body closes upstream, cancels run, and runs Dishka finalizer last."""
    timeline: list[str] = []
    observed_run_ids: list[str] = []
    cancelled_run_ids: list[str] = []
    upstream_stream = _ControllableSseStream(
        initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
        timeline=timeline,
        close_label="upstream_response_aclose",
        close_delay_seconds=0.02,
    )

    async def handle_request(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            observed_run_ids.append(_extract_run_id_from_request(request))
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                stream=upstream_stream,
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            run_id = request.url.path.strip("/").split("/")[2]
            await asyncio.sleep(0.02)
            cancelled_run_ids.append(run_id)
            timeline.append("remote_cancel_done")
            return httpx.Response(
                status.HTTP_200_OK,
                json={"run_id": run_id, "cancelled": True},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    transport = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_request(req)))
    app = _build_real_gateway_app(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        transport=transport,
        timeline=timeline,
    )

    async with app.router.lifespan_context(app):
        result = await drive_asgi_stream_request(
            app=app,
            method="POST",
            path="/diagnostics/console/chat/stream",
            json_body={"thread_id": "disconnect-after-body", "message": "stream turn"},
            disconnect_after_body_chunks=1,
        )

    assert result.status_code == status.HTTP_200_OK
    assert result.disconnect_injected is True
    assert len(result.body_chunks) == 1
    assert b"event: started" in result.body_chunks[0]
    assert upstream_stream.closed is True
    assert cancelled_run_ids == observed_run_ids
    assert result.remaining_request_tasks == ()
    assert timeline.index("upstream_response_aclose") < timeline.index("dishka_request_finalizer")
    assert timeline.index("runner_stream_calling_aclose") < timeline.index(
        "dishka_request_finalizer"
    )
    assert timeline.index("remote_cancel_done") < timeline.index("dishka_request_finalizer")


@pytest.mark.asyncio
async def test_chat_stream_cleanup_survives_recancellation_joins_task_and_repropagates(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Re-cancellation during cleanup must finish+join owned cancel task and re-propagate cancel."""
    timeline: list[str] = []
    cancel_entered = asyncio.Event()
    allow_cancel_finish = asyncio.Event()
    upstream_stream = _ControllableSseStream(
        initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
        timeline=timeline,
        close_label="upstream_response_aclose",
    )

    async def handle_recancel(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                stream=upstream_stream,
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            run_id = request.url.path.strip("/").split("/")[2]
            cancel_entered.set()
            await allow_cancel_finish.wait()
            timeline.append("remote_cancel_finished")
            return httpx.Response(
                status.HTTP_200_OK,
                json={"run_id": run_id, "cancelled": True},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    database, database_url = await _create_isolated_postgres_database()
    started_received = asyncio.Event()
    try:
        transport = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_recancel(req)))
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(5.0)) as client:
            runner_calling = RunnerCalling(client=client, base_url="http://127.0.0.1:8800")
            stream_calling = _TrackedRunnerStreamCalling(
                client=client,
                base_url="http://127.0.0.1:8800",
                timeout_seconds=5.0,
                timeline=timeline,
            )

            async def run_stream() -> None:
                gen = stream_chat_turn_sse(
                    database=database,
                    request=ConsoleChatRequest(thread_id="recancel-thread", message="hello"),
                    runner_calling=runner_calling,
                    runner_stream_calling=stream_calling,
                    runner_url="http://127.0.0.1:8800",
                )
                first = await anext(gen)
                assert b"event: started" in first
                started_received.set()
                await anext(gen)

            baseline = set(asyncio.all_tasks())
            stream_task = asyncio.create_task(run_stream(), name="chat-recancel-stream")
            await asyncio.wait_for(started_received.wait(), timeout=2.0)
            await asyncio.sleep(0.01)
            stream_task.cancel("initial-abort")
            await asyncio.wait_for(cancel_entered.wait(), timeout=2.0)
            stream_task.cancel("recancel-during-cleanup")
            await asyncio.sleep(0.03)
            allow_cancel_finish.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(stream_task, timeout=2.0)

            leaked = [
                t.get_name()
                for t in asyncio.all_tasks()
                if t not in baseline and t is not stream_task and not t.done()
            ]
            assert leaked == []
            assert upstream_stream.closed is True
            assert stream_calling.closed is True
            assert "remote_cancel_finished" in timeline

        # Second check: hanging remote cancel is bounded by CHAT_CLEANUP_GRACE_MS=500 and joined.
        hang_started = asyncio.Event()
        hang_cancelled = False
        hanging_stream = _ControllableSseStream(
            initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
        )

        async def handle_hanging_cancel(request: httpx.Request) -> httpx.Response:
            nonlocal hang_cancelled
            if request.method == "POST" and request.url.path == "/v1/runs/stream":
                return httpx.Response(
                    status.HTTP_200_OK,
                    headers={"content-type": "text/event-stream"},
                    stream=hanging_stream,
                )
            if request.method == "POST" and request.url.path.endswith("/cancel"):
                hang_started.set()
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    hang_cancelled = True
                    raise
                return httpx.Response(status.HTTP_200_OK, json={"run_id": "x", "cancelled": True})
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            hang_transport = _AsyncCallbackTransport(
                lambda req: asyncio.create_task(handle_hanging_cancel(req))
            )
            async with httpx.AsyncClient(
                transport=hang_transport,
                timeout=httpx.Timeout(5.0),
            ) as hang_client:
                baseline_hang = set(asyncio.all_tasks())
                gen = stream_chat_turn_sse(
                    database=database,
                    request=ConsoleChatRequest(thread_id="hang-cancel-thread", message="hello"),
                    runner_calling=RunnerCalling(
                        client=hang_client, base_url="http://127.0.0.1:8800"
                    ),
                    runner_stream_calling=RunnerStreamCalling(
                        client=hang_client,
                        base_url="http://127.0.0.1:8800",
                        timeout_seconds=5.0,
                    ),
                    runner_url="http://127.0.0.1:8800",
                )
                first_hang = await anext(gen)
                assert b"event: started" in first_hang
                await asyncio.wait_for(gen.aclose(), timeout=2.0)
                leaked_hang = [
                    t.get_name()
                    for t in asyncio.all_tasks()
                    if t not in baseline_hang and not t.done()
                ]
                assert hang_started.is_set()
                assert hang_cancelled is True
                assert leaked_hang == []
                assert "chat_stream_remote_cancel_unconfirmed" in caplog.text
    finally:
        await database.dispose()
        await drop_test_schema(database_url=database_url)


@pytest.mark.asyncio
async def test_chat_stream_cleanup_completes_remaining_steps_after_first_close_failure() -> None:
    """Failure in response.aclose or runner_stream_calling.aclose must not skip remaining cleanup."""
    database, database_url = await _create_isolated_postgres_database()
    try:
        # Subcase A: response.aclose() raises RuntimeError -> step 2 & step 3 still complete.
        timeline_a: list[str] = []
        cancelled_a: list[str] = []
        failing_stream = _ControllableSseStream(
            initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
            fail_first_close_with=RuntimeError("boom in response.aclose"),
        )

        async def handle_a(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/v1/runs/stream":
                return httpx.Response(
                    status.HTTP_200_OK,
                    headers={"content-type": "text/event-stream"},
                    stream=failing_stream,
                )
            if request.method == "POST" and request.url.path.endswith("/cancel"):
                run_id = request.url.path.strip("/").split("/")[2]
                cancelled_a.append(run_id)
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"run_id": run_id, "cancelled": True},
                )
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

        transport_a = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_a(req)))
        async with httpx.AsyncClient(transport=transport_a, timeout=httpx.Timeout(5.0)) as client_a:
            stream_calling_a = _TrackedRunnerStreamCalling(
                client=client_a,
                base_url="http://127.0.0.1:8800",
                timeout_seconds=5.0,
                timeline=timeline_a,
            )
            gen_a = stream_chat_turn_sse(
                database=database,
                request=ConsoleChatRequest(thread_id="close-fail-a", message="hi"),
                runner_calling=RunnerCalling(client=client_a, base_url="http://127.0.0.1:8800"),
                runner_stream_calling=stream_calling_a,
                runner_url="http://127.0.0.1:8800",
            )
            await anext(gen_a)
            await gen_a.aclose()
            assert failing_stream.close_calls == 1
            assert stream_calling_a.closed is True
            assert len(cancelled_a) == 1

        # Subcase B: runner_stream_calling.aclose() raises RuntimeError -> step 3 still completes.
        timeline_b: list[str] = []
        cancelled_b: list[str] = []
        healthy_stream = _ControllableSseStream(
            initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
        )

        async def handle_b(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/v1/runs/stream":
                return httpx.Response(
                    status.HTTP_200_OK,
                    headers={"content-type": "text/event-stream"},
                    stream=healthy_stream,
                )
            if request.method == "POST" and request.url.path.endswith("/cancel"):
                run_id = request.url.path.strip("/").split("/")[2]
                cancelled_b.append(run_id)
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"run_id": run_id, "cancelled": True},
                )
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

        transport_b = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_b(req)))
        async with httpx.AsyncClient(transport=transport_b, timeout=httpx.Timeout(5.0)) as client_b:
            stream_calling_b = _TrackedRunnerStreamCalling(
                client=client_b,
                base_url="http://127.0.0.1:8800",
                timeout_seconds=5.0,
                timeline=timeline_b,
                fail_close=True,
            )
            gen_b = stream_chat_turn_sse(
                database=database,
                request=ConsoleChatRequest(thread_id="close-fail-b", message="hi"),
                runner_calling=RunnerCalling(client=client_b, base_url="http://127.0.0.1:8800"),
                runner_stream_calling=stream_calling_b,
                runner_url="http://127.0.0.1:8800",
            )
            await anext(gen_b)
            await gen_b.aclose()
            assert healthy_stream.closed is True
            assert len(cancelled_b) == 1
    finally:
        await database.dispose()
        await drop_test_schema(database_url=database_url)


@pytest.mark.asyncio
async def test_chat_stream_cancel_receipt_classification_logs_unconfirmed_outcomes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """200/cancelled=false, 404, 5xx, run_id mismatch, and timeout all log cancel_unconfirmed."""
    database, database_url = await _create_isolated_postgres_database()
    scenarios: tuple[tuple[str, str | None], ...] = (
        ("cancelled_false", "cancelled_false"),
        ("http_404", "http_404"),
        ("http_500", "http_5xx"),
        ("run_id_mismatch", "run_id_mismatch"),
        ("timeout", "timeout"),
        ("accepted", None),
    )
    try:
        for scenario, expected_reason in scenarios:
            caplog.clear()
            stream = _ControllableSseStream(
                initial_chunks=(b'event: started\ndata: {"provider":"codex"}\n\n',),
            )

            async def handle_case(
                request: httpx.Request,
                *,
                case_name: str = scenario,
                case_stream: _ControllableSseStream = stream,
            ) -> httpx.Response:
                if request.method == "POST" and request.url.path == "/v1/runs/stream":
                    return httpx.Response(
                        status.HTTP_200_OK,
                        headers={"content-type": "text/event-stream"},
                        stream=case_stream,
                    )
                if request.method == "POST" and request.url.path.endswith("/cancel"):
                    run_id = request.url.path.strip("/").split("/")[2]
                    if case_name == "cancelled_false":
                        return httpx.Response(
                            status.HTTP_200_OK,
                            json={"run_id": run_id, "cancelled": False},
                        )
                    if case_name == "http_404":
                        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})
                    if case_name == "http_500":
                        return httpx.Response(
                            status.HTTP_500_INTERNAL_SERVER_ERROR,
                            json={"code": "INTERNAL"},
                        )
                    if case_name == "run_id_mismatch":
                        return httpx.Response(
                            status.HTTP_200_OK,
                            json={"run_id": f"{run_id}-other", "cancelled": True},
                        )
                    if case_name == "timeout":
                        raise httpx.ReadTimeout("cancel timed out", request=request)
                    return httpx.Response(
                        status.HTTP_200_OK,
                        json={"run_id": run_id, "cancelled": True},
                    )
                return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

            transport = _AsyncCallbackTransport(
                lambda req, fn=handle_case: asyncio.create_task(fn(req))
            )
            with caplog.at_level(logging.INFO):
                async with httpx.AsyncClient(
                    transport=transport,
                    timeout=httpx.Timeout(5.0),
                ) as client:
                    gen = stream_chat_turn_sse(
                        database=database,
                        request=ConsoleChatRequest(
                            thread_id=f"cancel-outcome-{scenario}",
                            message="hello",
                        ),
                        runner_calling=RunnerCalling(
                            client=client, base_url="http://127.0.0.1:8800"
                        ),
                        runner_stream_calling=RunnerStreamCalling(
                            client=client,
                            base_url="http://127.0.0.1:8800",
                            timeout_seconds=5.0,
                        ),
                        runner_url="http://127.0.0.1:8800",
                    )
                    await anext(gen)
                    await gen.aclose()

            unconfirmed_records = [
                rec
                for rec in caplog.records
                if "chat_stream_remote_cancel_unconfirmed" in rec.getMessage()
            ]
            assert "run_termination_confirmed" not in caplog.text
            if expected_reason is not None:
                assert len(unconfirmed_records) == 1, f"expected unconfirmed log for {scenario}"
                assert unconfirmed_records[0].__dict__.get("cancel_outcome") == "cancel_unconfirmed"
                assert unconfirmed_records[0].__dict__.get("reason") == expected_reason
            else:
                assert unconfirmed_records == []
    finally:
        await database.dispose()
        await drop_test_schema(database_url=database_url)


@pytest.mark.asyncio
async def test_plan_handoff_stream_disconnect_closes_upstream_and_recovers_after_first_close_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gateway plan-handoff disconnect closes upstream and second cleanup reclaims after first failure."""
    # Part A: Real Gateway create_app + setup_dishka + lifespan ASGI disconnect after first body.
    timeline: list[str] = []
    upstream_stream = _ControllableSseStream(
        initial_chunks=(b'event: progress\ndata: {"phase":"draft"}\n\n',),
        timeline=timeline,
        close_label="upstream_response_aclose",
        close_delay_seconds=0.02,
    )

    async def handle_gateway_handoff(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "POST"
            and request.url.path == "/v1/discussions/disc-plan-1/plan-handoff/stream"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                stream=upstream_stream,
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    transport = _AsyncCallbackTransport(
        lambda req: asyncio.create_task(handle_gateway_handoff(req))
    )
    app = _build_real_gateway_app(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        transport=transport,
        timeline=timeline,
    )

    async with app.router.lifespan_context(app):
        result = await drive_asgi_stream_request(
            app=app,
            method="POST",
            path="/diagnostics/console/discussions/disc-plan-1/plan-handoff/stream",
            json_body={},
            disconnect_after_body_chunks=1,
        )

    assert result.status_code == status.HTTP_200_OK
    assert result.disconnect_injected is True
    assert len(result.body_chunks) == 1
    assert b"event: progress" in result.body_chunks[0]
    assert upstream_stream.closed is True
    assert result.remaining_request_tasks == ()
    assert "dishka_event_calling_finalizer" in timeline
    assert timeline.index("upstream_response_aclose") < timeline.index(
        "dishka_event_calling_finalizer"
    )

    # Part B: Dual-cleanup recovery when first cleanup fails (RuntimeError) or is cancelled.
    for first_error in (
        RuntimeError("first on_close failed"),
        asyncio.CancelledError("first on_close cancelled"),
    ):
        dual_stream = _ControllableSseStream(
            initial_chunks=(b'event: progress\ndata: {"phase":"draft"}\n\n',),
            fail_first_close_with=first_error,
        )

        async def handle_dual(
            request: httpx.Request,
            *,
            bound_stream: _ControllableSseStream = dual_stream,
        ) -> httpx.Response:
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                stream=bound_stream,
            )

        dual_transport = _AsyncCallbackTransport(
            lambda req, fn=handle_dual: asyncio.create_task(fn(req))
        )
        flaky_calling = _FlakyFirstCloseEventCalling(
            base_url="https://orchestration.example.test",
            timeout_seconds=5.0,
            transport=dual_transport,
            first_close_error=first_error,
        )
        sse_response = await open_discussion_plan_handoff_stream_response(
            calling=flaky_calling,
            session_id="disc-plan-dual",
            request=PlanDiscussionHandoffRequest(),
        )

        disconnect_trigger = asyncio.Event()

        async def _receive(
            *,
            ev: asyncio.Event = disconnect_trigger,
        ) -> dict[str, str]:
            await ev.wait()
            return {"type": "http.disconnect"}

        async def _send(
            msg: dict[str, str | int | bool | bytes | list[tuple[bytes, bytes]]],
            *,
            ev: asyncio.Event = disconnect_trigger,
        ) -> None:
            if msg.get("type") == "http.response.body" and msg.get("body"):
                ev.set()

        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}}
        try:
            await sse_response(scope, _receive, _send)
        except asyncio.CancelledError:
            if not isinstance(first_error, asyncio.CancelledError):
                raise

        assert dual_stream.close_calls >= 2
        assert dual_stream.closed is True
        assert flaky_calling.aclose_attempts >= 2
        assert flaky_calling.aclose_succeeded is True


class _MidstreamErrorSseStream(httpx.AsyncByteStream):
    """SSE stream that emits one started frame then raises httpx.RemoteProtocolError."""

    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'event: started\ndata: {"provider":"codex"}\n\n'
        raise httpx.RemoteProtocolError("runner stream dropped mid-turn")

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_chat_stream_midstream_http_error_persists_failure_frame_and_cancels_remote() -> None:
    """Mid-stream Runner transport drops must emit a persisted final error frame and cancel run."""
    database, database_url = await _create_isolated_postgres_database()
    cancelled_run_ids: list[str] = []
    failing_stream = _MidstreamErrorSseStream()

    async def handle_midstream(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                stream=failing_stream,
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            run_id = request.url.path.strip("/").split("/")[2]
            cancelled_run_ids.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={"run_id": run_id, "cancelled": True},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    try:
        transport = _AsyncCallbackTransport(lambda req: asyncio.create_task(handle_midstream(req)))
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(5.0)) as client:
            frames: list[bytes] = []
            async for chunk in stream_chat_turn_sse(
                database=database,
                request=ConsoleChatRequest(thread_id="midstream-drop-thread", message="hello"),
                runner_calling=RunnerCalling(client=client, base_url="http://127.0.0.1:8800"),
                runner_stream_calling=RunnerStreamCalling(
                    client=client,
                    base_url="http://127.0.0.1:8800",
                    timeout_seconds=5.0,
                ),
                runner_url="http://127.0.0.1:8800",
            ):
                frames.append(chunk)

        assert len(frames) == 2
        assert b"event: started" in frames[0]
        assert b"event: final" in frames[1]
        assert b'"execution_status":"unavailable"' in frames[1]
        assert b'"error_code":"cli_not_found"' in frames[1]
        assert failing_stream.closed is True
        assert len(cancelled_run_ids) == 1
    finally:
        await database.dispose()
        await drop_test_schema(database_url=database_url)


def test_non_streaming_chat_turn_holds_zero_db_sessions_during_runner_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /diagnostics/console/chat must not hold a DB session open while awaiting Runner."""

    async def _noop_schedule_tick(self: ConsoleScheduleRunner) -> None:
        _ = self

    monkeypatch.setattr(ConsoleScheduleRunner, "_run_tick", _noop_schedule_tick)
    open_sessions = 0
    sessions_seen_during_runner: list[int] = []
    original_create_session = ConsoleDatabase.create_session

    def tracked_create_session(self: ConsoleDatabase) -> AsyncSession:
        nonlocal open_sessions
        session = original_create_session(self)
        open_sessions += 1
        original_close = session.close
        closed_once = False

        async def wrapped_close() -> None:
            nonlocal open_sessions, closed_once
            try:
                await original_close()
            finally:
                if not closed_once:
                    closed_once = True
                    open_sessions -= 1

        monkeypatch.setattr(session, "close", wrapped_close)
        return session

    monkeypatch.setattr(ConsoleDatabase, "create_session", tracked_create_session)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs":
            sessions_seen_during_runner.append(open_sessions)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": "run-no-session-hold",
                    "execution_status": "completed",
                    "reply": "done cleanly",
                    "latency_ms": 12,
                    "events": [],
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    client = GatewayTestClientBuilder().with_handler(handler).build_client()
    with client:
        response = client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "no-hold-thread", "message": "ping"},
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["reply"] == "done cleanly"

    assert sessions_seen_during_runner == [0]
    assert open_sessions == 0
