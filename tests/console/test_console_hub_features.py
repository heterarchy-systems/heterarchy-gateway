"""Console chat and Broker settings route tests."""

import asyncio
import json
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.utils import (
    skill_scan_utils as console_skill_scan_utils,
)
from app.shared.types.base_types import JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema


def _runner_client(
    *,
    handler: Callable[[httpx.Request], httpx.Response],
    runner_config_handler: Callable[[httpx.Request], httpx.Response] | None,
) -> TestClient:
    builder = GatewayTestClientBuilder().with_handler(handler)
    if runner_config_handler is not None:
        builder.with_runner_config_handler(runner_config_handler)
    return builder.build_client()


def _runner_run_response(
    *,
    run_id: str,
    provider: str,
    model_id: str,
    effect: str,
    workspace_bound: bool = False,
    execution_status: str = "completed",
    error_code: str | None = None,
    diagnostic: str | None = None,
    reply: str | None = None,
    reasoning_summary: str | None = None,
    events: list[dict[str, str | int | None]] | None = None,
    latency_ms: int = 12,
) -> dict[str, str | int | bool | list[dict[str, str | int | None]] | None]:
    return {
        "run_id": run_id,
        "provider": provider,
        "model_id": model_id,
        "effect": effect,
        "workspace_bound": workspace_bound,
        "execution_status": execution_status,
        "error_code": error_code,
        "diagnostic": diagnostic,
        "exit_code": 0 if execution_status == "completed" else 1,
        "reply": reply,
        "reasoning_summary": reasoning_summary,
        "events": events or [],
        "pid": 4242,
        "pgid": 4242,
        "boot_id": "boot-test",
        "process_start_time": "2026-11-22T00:00:00Z",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "latency_ms": latency_ms,
    }


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Gateway client whose console ORM persistence lives in an isolated database."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        # Project delete first reads the project's Organization; these projects have none.
        path = request.url.path
        if path.startswith("/internal/v1/workspaces/") and path.endswith("/organizations"):
            workspace_id = path.split("/")[4]
            empty = {"workspaceId": workspace_id, "organizations": []}
            return httpx.Response(200, json=empty)
        if path.startswith("/internal/v1/workspaces/") and path.endswith("/organization"):
            workspace_id = path.split("/")[4]
            empty = {"workspaceId": workspace_id, "organization": None, "activity": None}
            return httpx.Response(200, json=empty)
        return httpx.Response(404, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handler).build_client() as test_client:
        yield test_client


@pytest.fixture
def listeners() -> Iterator[list[str]]:
    """Four loopback TCP listeners standing in for two healthy Broker nodes."""
    sockets: list[socket.socket] = []
    for _ in range(4):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        sockets.append(listener)
    try:
        yield [f"127.0.0.1:{item.getsockname()[1]}" for item in sockets]
    finally:
        for item in sockets:
            item.close()


def _free_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


def _cli_tool_stub(
    *,
    tool: str,
    display_name: str,
    path: Path | None,
    json_stream_mode: str,
) -> dict[str, JsonValue]:
    configured = str(path) if path is not None else None
    return {
        "tool": tool,
        "display_name": display_name,
        "configured_path": configured,
        "effective_path": configured,
        "source": "configured" if configured is not None else "not_found",
        "detected_candidates": [configured] if configured is not None else [],
        "executable_valid": configured is not None,
        "version": f"{tool}-cli 9.9.9" if configured is not None else None,
        "login_state": "logged_in" if configured is not None else "unknown",
        "login_detail": "Logged in" if configured is not None else "Not configured",
        "json_stream_mode": json_stream_mode,
        "notes": [],
    }


def test_chat_runs_registered_codex_and_persists_actual_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    codex = _write_fake_cli(tmp_path / "bin", "codex", "exit 0")
    captured_runs: list[dict[str, str | bool | int | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            return httpx.Response(200, json=json.loads(request.content))
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(
                200,
                json={
                    "tools": [
                        _cli_tool_stub(
                            tool="codex",
                            display_name="Codex CLI",
                            path=codex,
                            json_stream_mode="codex exec --json",
                        ),
                        _cli_tool_stub(
                            tool="agy",
                            display_name="Antigravity CLI (agy)",
                            path=None,
                            json_stream_mode="agy --output-format stream-json",
                        ),
                    ],
                    "detected_at_ms": 1700000000000,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content)
            captured_runs.append(body)
            return httpx.Response(
                200,
                json=_runner_run_response(
                    run_id=body["run_id"],
                    provider=body["provider"],
                    model_id=body["model_id"],
                    effect=body["effect"],
                    execution_status="completed",
                    reply="Generated by Codex CLI.",
                    reasoning_summary="Codex emitted summary",
                    events=[
                        {
                            "sequence": 1,
                            "event_type": "item.completed",
                            "item_type": "reasoning",
                            "status": None,
                        },
                        {
                            "sequence": 2,
                            "event_type": "item.completed",
                            "item_type": "agent_message",
                            "status": None,
                        },
                        {
                            "sequence": 3,
                            "event_type": "turn.completed",
                            "item_type": None,
                            "status": "completed",
                        },
                    ],
                ),
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(
        handler=handler,
        runner_config_handler=handler,
    ) as test_client:
        assert (
            test_client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "codex", "path": str(codex)},
            ).status_code
            == 200
        )

        response = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "thread-1",
                "message": "안녕",
                "model_id": "gpt-6.2-sol",
                "effect": "xhigh",
                "fast_mode": True,
                "attached_skills": ["code_core_skills"],
                "workspace_id": None,
            },
        )

        assert response.status_code == 200
        result = response.json()
        assert result["execution_status"] == "completed"
        assert result["error_code"] is None
        assert result["reply"] == "Generated by Codex CLI."
        assert result["reasoning_summary"] == "Codex emitted summary"
        assert result["latency_ms"] >= 0
        assert [message["role"] for message in result["messages"]] == ["user", "assistant"]
        assert result["messages"][0]["attached_skills"] == ["$code_core_skills"]
        assert [event["item_type"] for event in result["events"]] == [
            "reasoning",
            "agent_message",
            None,
        ]
        first_run = captured_runs[0]
        assert first_run["provider"] == "codex"
        assert first_run["binary_override"] == str(codex)
        assert first_run["model_id"] == "gpt-6.2-sol"
        assert first_run["effect"] == "xhigh"
        assert first_run["approval_mode"] == "read-only"
        assert first_run["enable_web_search"] is False
        assert first_run["workspace_path"] is None
        assert first_run["prompt"] == "안녕"

        second = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "thread-1",
                "message": "Follow up",
                "approvalMode": "full-access",
                "workspace_id": None,
            },
        )
        assert second.status_code == 200
        assert len(second.json()["messages"]) == 4
        assert "Generated by Codex CLI." in str(captured_runs[1]["prompt"])
        assert captured_runs[1]["approval_mode"] == "full-access"

        third = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "thread-1",
                "message": "Workspace turn",
                "workspace_id": None,
                "approval_mode": "workspace-write",
            },
        )
        assert third.status_code == 200
        assert captured_runs[2]["approval_mode"] == "workspace-write"

        invalid_approval = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "thread-1",
                "message": "Bad approval",
                "workspace_id": None,
                "approvalMode": "full_access",
            },
        )
        assert invalid_approval.status_code == 422

        history = test_client.get("/diagnostics/console/chat/thread-1")
        assert history.status_code == 200
        assert history.json()["messages"][0]["content"] == "안녕"
        assert len(history.json()["messages"]) == 6

        deleted = test_client.delete("/diagnostics/console/chat/thread-1")
        assert deleted.status_code == 200
        assert deleted.json() == {"thread_id": "thread-1", "deleted_messages": 6}
        assert test_client.get("/diagnostics/console/chat/thread-1").json()["messages"] == []


def test_chat_runs_registered_agy_and_claude_providers_and_maps_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify agy and claude binary override forwarding and failure redaction."""

    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    bins = {
        "agy": _write_fake_cli(tmp_path / "bin", "agy", "exit 0"),
        "claude": _write_fake_cli(tmp_path / "bin", "claude", "exit 0"),
    }
    recorded_runs: list[dict[str, JsonValue]] = []
    fail_mode: str | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            return httpx.Response(200, json=json.loads(request.content))
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(
                200,
                json={
                    "tools": [
                        _cli_tool_stub(
                            tool="agy",
                            display_name="Antigravity CLI (agy)",
                            path=bins["agy"],
                            json_stream_mode="agy --output-format stream-json",
                        ),
                        _cli_tool_stub(
                            tool="claude",
                            display_name="Claude Code CLI",
                            path=bins["claude"],
                            json_stream_mode="claude -p --output-format stream-json",
                        ),
                    ],
                    "detected_at_ms": 1700000000000,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/runs":
            body: dict[str, JsonValue] = json.loads(request.content)
            recorded_runs.append(body)
            if fail_mode == "cli_failed":
                return httpx.Response(
                    200,
                    json=_runner_run_response(
                        run_id=str(body["run_id"]),
                        provider=str(body["provider"]),
                        model_id=str(body["model_id"]),
                        effect=str(body["effect"]),
                        execution_status="failed",
                        error_code="CLI_FAILED",
                        diagnostic="partial response",
                        reply=None,
                    ),
                )
            if fail_mode == "auth_required":
                return httpx.Response(
                    200,
                    json=_runner_run_response(
                        run_id=str(body["run_id"]),
                        provider=str(body["provider"]),
                        model_id=str(body["model_id"]),
                        effect=str(body["effect"]),
                        execution_status="unavailable",
                        error_code="CLI_AUTH_REQUIRED",
                        diagnostic="claude.ai oauth token=CLAUDE_SECRET",
                    ),
                )
            provider = str(body["provider"])
            return httpx.Response(
                200,
                json=_runner_run_response(
                    run_id=str(body["run_id"]),
                    provider=provider,
                    model_id=str(body["model_id"]),
                    effect=str(body["effect"]),
                    execution_status="completed",
                    reply=f"Generated by {provider} CLI.",
                    reasoning_summary=f"{provider} summary",
                    events=[
                        {
                            "sequence": idx,
                            "event_type": ev_type,
                            "item_type": None,
                            "status": None,
                        }
                        for idx, ev_type in enumerate(("init", "step_update", "result"), start=1)
                    ],
                ),
            )
        return httpx.Response(404, json={"detail": "not found"})

    provider_cases: dict[str, tuple[str, str, str, str, str, str]] = {
        "agy": (
            "claude-opus-5-5-high",
            "high",
            "cli_failed",
            "failed",
            "cli_failed",
            "partial response",
        ),
        "claude": (
            "claude-sonnet-5-5",
            "max",
            "auth_required",
            "unavailable",
            "cli_auth_required",
            "CLAUDE_SECRET",
        ),
    }

    with _runner_client(
        handler=handler,
        runner_config_handler=handler,
    ) as test_client:
        for provider, (
            model_id,
            effect,
            err_mode,
            expected_status,
            expected_code,
            secret_token,
        ) in provider_cases.items():
            assert (
                test_client.post(
                    "/diagnostics/console/cli/path",
                    json={"tool": provider, "path": str(bins[provider])},
                ).status_code
                == 200
            )
            fail_mode = None
            ok = test_client.post(
                "/diagnostics/console/chat",
                json={
                    "thread_id": f"{provider}-thread",
                    "message": "Reply OK",
                    "provider": provider,
                    "model_id": model_id,
                    "effect": effect,
                    "workspace_id": None,
                },
            )
            assert ok.status_code == 200
            ok_body = ok.json()
            assert ok_body["provider"] == provider
            assert ok_body["execution_status"] == "completed"
            assert ok_body["reply"] == f"Generated by {provider} CLI."
            assert recorded_runs[-1]["binary_override"] == str(bins[provider])
            assert recorded_runs[-1]["model_id"] == model_id
            assert recorded_runs[-1]["effect"] == effect

            fail_mode = err_mode
            err = test_client.post(
                "/diagnostics/console/chat",
                json={
                    "thread_id": f"{provider}-err",
                    "message": "Check failure",
                    "provider": provider,
                    "model_id": model_id,
                    "effect": effect,
                    "workspace_id": None,
                },
            )
            assert err.status_code == 200
            assert err.json()["execution_status"] == expected_status
            assert err.json()["error_code"] == expected_code
            assert secret_token not in err.text


def test_chat_maps_runner_error_codes_and_unreachable_runner_without_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    mode = "not_found"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "unreachable":
            raise httpx.ConnectError("runner down", request=request)
        if mode == "http_500":
            return httpx.Response(500, json={"code": "INTERNAL", "message": "runner error"})
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content)
            if mode == "auth":
                return httpx.Response(
                    200,
                    json=_runner_run_response(
                        run_id=body["run_id"],
                        provider=body["provider"],
                        model_id=body["model_id"],
                        effect=body["effect"],
                        execution_status="unavailable",
                        error_code="CLI_AUTH_REQUIRED",
                        diagnostic="authentication required token=SECRET_VALUE",
                    ),
                )
            if mode == "cancelled":
                return httpx.Response(
                    200,
                    json=_runner_run_response(
                        run_id=body["run_id"],
                        provider=body["provider"],
                        model_id=body["model_id"],
                        effect=body["effect"],
                        execution_status="failed",
                        error_code="CLI_CANCELLED",
                        diagnostic="cancelled by user",
                    ),
                )
            return httpx.Response(
                200,
                json=_runner_run_response(
                    run_id=body["run_id"],
                    provider=body["provider"],
                    model_id=body["model_id"],
                    effect=body["effect"],
                    execution_status="unavailable",
                    error_code="CLI_NOT_FOUND",
                    diagnostic="binary missing",
                ),
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(handler=handler, runner_config_handler=None) as test_client:
        missing = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "missing-cli",
                "message": "Hello",
                "provider": "agy",
                "workspace_id": None,
            },
        )
        assert missing.status_code == 200
        missing_body = missing.json()
        assert missing_body["execution_status"] == "unavailable"
        assert missing_body["error_code"] == "cli_not_found"
        assert "Settings → CLI 연결" in missing_body["reply"]
        assert (
            test_client.get("/diagnostics/console/chat/missing-cli").json()["messages"][-1][
                "content"
            ]
            == missing_body["reply"]
        )

        mode = "auth"
        login = test_client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "login-required", "message": "Hello", "workspace_id": None},
        )
        assert login.status_code == 200
        login_body = login.json()
        assert login_body["execution_status"] == "unavailable"
        assert login_body["error_code"] == "cli_auth_required"
        assert "login" in login_body["reply"].lower()
        assert "Settings → CLI 연결" in login_body["reply"]
        assert "SECRET_VALUE" not in login.text
        assert "authentication required" not in login.text

        mode = "cancelled"
        cancelled = test_client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "cancelled-run", "workspace_id": None, "message": "Hello"},
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["execution_status"] == "failed"
        assert cancelled.json()["error_code"] == "cli_failed"

        mode = "unreachable"
        down = test_client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "runner-down", "workspace_id": None, "message": "Hello"},
        )
        assert down.status_code == 200
        assert down.json()["execution_status"] == "unavailable"
        assert down.json()["error_code"] == "cli_not_found"
        assert "heterarchy-runner" in down.json()["reply"]

        mode = "http_500"
        http_err = test_client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "cli-process-io", "workspace_id": None, "message": "Hello"},
        )
        assert http_err.status_code == 200
        assert http_err.json()["execution_status"] == "failed"
        assert http_err.json()["error_code"] == "cli_failed"


def test_local_console_routes_reject_untrusted_origin_or_forwarded_peer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"untrusted request reached Runner upstream: {request.url}")

    cases: dict[str, tuple[str, str, dict[str, str | int] | None, dict[str, str]]] = {
        "chat_remote_origin": (
            "POST",
            "/diagnostics/console/chat",
            {"thread_id": "remote", "workspace_id": None, "message": "Hello"},
            {"Origin": "https://attacker.example"},
        ),
        "chat_forwarded": (
            "POST",
            "/diagnostics/console/chat",
            {"thread_id": "forwarded", "workspace_id": None, "message": "Hello"},
            {"X-Forwarded-For": "127.0.0.1"},
        ),
        "history_remote_origin": (
            "GET",
            "/diagnostics/console/chat/private-thread",
            None,
            {"Origin": "https://attacker.example"},
        ),
        "cli_status_remote_origin": (
            "GET",
            "/diagnostics/console/cli",
            None,
            {"Origin": "https://attacker.example"},
        ),
        "cli_path_remote_origin": (
            "POST",
            "/diagnostics/console/cli/path",
            {"tool": "codex", "path": str(tmp_path / "untrusted-cli")},
            {"Origin": "https://attacker.example"},
        ),
        "turn_limits_read_remote_origin": (
            "GET",
            "/diagnostics/console/turn-limits",
            None,
            {"Origin": "https://attacker.example"},
        ),
        "turn_limits_update_remote_origin": (
            "PUT",
            "/diagnostics/console/turn-limits",
            {"verdictTurnMinutes": 90},
            {"Origin": "https://attacker.example"},
        ),
    }

    with _runner_client(handler=handler, runner_config_handler=None) as test_client:
        for case_name, (method, path, payload, headers) in cases.items():
            resp = test_client.request(method, path, json=payload, headers=headers)
            assert resp.status_code == 403, case_name


def test_chat_rejects_unsafe_cli_tokens_before_launch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"invalid request reached Runner upstream: {request.url}")

    with _runner_client(handler=handler, runner_config_handler=None) as test_client:
        invalid_payloads = (
            {"model_id": "gpt-6.2-sol\n--skip-git-repo-check"},
            {"effect": 'high" -c features.shell_tool=true'},
            {"message": "unsafe\x00prompt"},
            {"workspace_path": "relative/project/path"},
            {"workspace_path": "/Users/dev/bad\npath"},
        )
        for index, invalid in enumerate(invalid_payloads):
            payload = {
                "workspace_id": None,
                "thread_id": f"invalid-{index}",
                "message": "Hello",
                **invalid,
            }
            response = test_client.post("/diagnostics/console/chat", json=payload)
            assert response.status_code == 422


def test_chat_binds_workspace_cwd_enables_live_web_search_and_injects_attached_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bind verified project cwd, pass enable_web_search, and inject SKILL.md bodies in prompt."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    project_dir = tmp_path / "debate-project"
    project_dir.mkdir()
    skill_dir = tmp_path / "skills" / "debate-clarity"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: debate-clarity\ndescription: Cite files and sources.\n---\nAlways cite evidence.",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.console.utils.chat_context_utils.read_antigravity_skills",
        lambda: [],
    )
    monkeypatch.setattr(
        "app.console.utils.chat_context_utils.read_codex_skills",
        lambda: console_skill_scan_utils.scan_skills_in_dir(
            root=tmp_path / "skills",
            client_name="codex",
            allow_symlinks=True,
        ),
    )

    captured_payloads: list[dict[str, str | bool | int | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content)
            captured_payloads.append(body)
            return httpx.Response(
                200,
                json=_runner_run_response(
                    run_id=body["run_id"],
                    provider=body["provider"],
                    model_id=body["model_id"],
                    effect=body["effect"],
                    workspace_bound=True,
                    execution_status="completed",
                    reply="Evidence-backed debate reply.",
                ),
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(handler=handler, runner_config_handler=None) as test_client:
        response = test_client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "debate-thread-1",
                "workspace_name": "debate-project",
                "workspace_path": str(project_dir),
                "enable_web_search": True,
                "attached_skills": ["debate-clarity"],
                "message": "Inspect the repo and search the web.",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
                "workspace_id": None,
            },
        )

        assert response.status_code == 200
        assert response.json()["execution_status"] == "completed"
        sent = captured_payloads[0]
        assert Path(str(sent["workspace_path"])).resolve() == project_dir.resolve()
        assert sent["enable_web_search"] is True
        assert sent["approval_mode"] == "read-only"
        prompt = str(sent["prompt"])
        assert '<attached_skill id="debate-clarity">' in prompt
        assert "Always cite evidence." in prompt
        assert "Inspect the repo and search the web." in prompt


def test_chat_leaves_turn_deadline_to_runner_and_maps_its_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    captured_timeouts: list[int | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content)
            captured_timeouts.append(body["timeout_ms"])
            return httpx.Response(
                200,
                json=_runner_run_response(
                    run_id=body["run_id"],
                    provider=body["provider"],
                    model_id=body["model_id"],
                    effect=body["effect"],
                    execution_status="failed",
                    error_code="CLI_TIMEOUT",
                    diagnostic="timed out",
                ),
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(handler=handler, runner_config_handler=None) as test_client:
        response = test_client.post(
            "/diagnostics/console/chat",
            json={"thread_id": "timed-out", "message": "wait", "workspace_id": None},
        )
        assert response.status_code == 200
        assert captured_timeouts == [None]
        assert response.json()["execution_status"] == "failed"
        assert response.json()["error_code"] == "cli_timeout"


def test_broker_settings_default_update_and_probe(client: TestClient, listeners: list[str]) -> None:
    default = client.get("/diagnostics/console/broker").json()
    assert default["mode"] == "single_node"
    assert default["broker_address"] == "127.0.0.1:8811"
    assert default["operations_address"] == "127.0.0.1:9811"
    assert default["quorum_size"] == 1
    assert len(default["nodes"]) == 1

    single = client.post(
        "/diagnostics/console/broker",
        json={
            "mode": "single_node",
            "broker_address": listeners[0],
            "quorum_size": 1,
            "fencing_epoch": 1,
            "operations_address": listeners[1],
        },
    ).json()
    assert single["quorum_size"] == 1
    assert single["healthy"] is True
    assert single["nodes"][0]["health_ok"] is True
    assert single["orchestration_sync_status"].startswith("skipped")
    assert "TCP probe: 1/1 nodes healthy" in single["last_probe_detail"]
    assert "/internal/v1/broker-config" in single["last_probe_detail"]

    dead = _free_address()
    cluster = client.post(
        "/diagnostics/console/broker",
        json={
            "mode": "cluster",
            "broker_address": listeners[0],
            "operations_address": listeners[1],
            "cluster_nodes": [
                {"node_id": 1, "broker_address": listeners[0], "operations_address": listeners[1]},
                {"node_id": 2, "broker_address": listeners[2], "operations_address": listeners[3]},
                {"node_id": 3, "broker_address": dead, "operations_address": dead},
            ],
            "quorum_size": 2,
            "fencing_epoch": 7,
        },
    ).json()
    assert cluster["mode"] == "cluster"
    assert cluster["quorum_size"] == 2
    assert cluster["fencing_epoch"] == 7
    assert [n["health_ok"] for n in cluster["nodes"]] == [True, True, False]
    assert cluster["healthy"] is True

    probed = client.post("/diagnostics/console/broker/probe").json()
    assert probed["mode"] == "cluster"
    assert probed["tls_enabled"] is False
    assert probed["probed_at_ms"] > 0
    assert len(probed["nodes"]) == 3

    invalid = client.post(
        "/diagnostics/console/broker",
        json={
            "mode": "mesh",
            "broker_address": "127.0.0.1:1",
            "quorum_size": 1,
            "fencing_epoch": 1,
            "operations_address": "127.0.0.1:2",
        },
    )
    assert invalid.status_code == 422
    too_big_quorum = client.post(
        "/diagnostics/console/broker",
        json={
            "mode": "cluster",
            "broker_address": "127.0.0.1:8811",
            "operations_address": "127.0.0.1:9811",
            "fencing_epoch": 1,
            "quorum_size": 4,
        },
    )
    assert too_big_quorum.status_code == 422


def test_chat_model_policy_rejects_retired_and_accepts_active_models(client: TestClient) -> None:
    """Reject retired chat models with 422 while preserving active model catalog acceptance."""
    for retired_chat_model in (
        "gpt-5.6-sol",
        "gpt-6-sol",
        "gemini-3.8-flash",
    ):
        chat_rejected = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "t-retired",
                "message": "hi",
                "model_id": retired_chat_model,
                "workspace_id": None,
            },
        )
        assert chat_rejected.status_code == 422, retired_chat_model

    for active_chat_model in ("gpt-6.2-sol", "claude-opus-5-5", "gemini-4-neon"):
        validated_req = ConsoleChatRequest(
            thread_id="t-active-catalog",
            message="hi",
            model_id=active_chat_model,
            workspace_id=None,
        )
        assert validated_req.model_id == active_chat_model


@dataclass(slots=True)
class _StubOrchestrationState:
    mode: str
    broker_address: str
    operations_address: str
    nodes: list[dict[str, str | int]]
    status_code: int
    put_count: int
    get_count: int
    seen_auth_headers: list[str]
    unreachable: bool


def test_broker_upstream_readback_and_probe_detail(
    listeners: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "operator.token").write_text("secret-op-token\n", encoding="utf-8")
    original_open_connection = asyncio.open_connection
    probe_addresses: list[tuple[str, int]] = []

    async def open_compose_probe_target(
        host: str,
        port: int,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Resolve the Compose host alias to the fixture's loopback listener."""
        probe_addresses.append((host, port))
        target_host = "127.0.0.1" if host == "host.docker.internal" else host
        result = await original_open_connection(host=target_host, port=port)
        return result

    monkeypatch.setattr(asyncio, "open_connection", open_compose_probe_target)

    stub_state = _StubOrchestrationState(
        mode="single_node",
        broker_address="127.0.0.1:8811",
        operations_address="127.0.0.1:9811",
        nodes=[
            {"nodeId": 1, "brokerAddress": "127.0.0.1:8811", "operationsAddress": "127.0.0.1:9811"},
            {"nodeId": 2, "brokerAddress": "127.0.0.1:8811", "operationsAddress": "127.0.0.1:9811"},
            {"nodeId": 3, "brokerAddress": "127.0.0.1:8811", "operationsAddress": "127.0.0.1:9811"},
        ],
        status_code=200,
        put_count=0,
        get_count=0,
        seen_auth_headers=[],
        unreachable=False,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if auth:
            stub_state.seen_auth_headers.append(auth)
        if stub_state.unreachable:
            raise httpx.ConnectError("connection refused", request=request)
        if stub_state.status_code != 200:
            return httpx.Response(
                stub_state.status_code,
                json={"error": "upstream unavailable"},
                request=request,
            )
        if request.url.path == "/internal/v1/broker-config" and request.method == "PUT":
            stub_state.put_count += 1
            parsed = json.loads(request.content.decode("utf-8"))
            if "brokerAddress" in parsed:
                stub_state.mode = "single_node"
                stub_state.broker_address = str(parsed["brokerAddress"])
                stub_state.operations_address = str(parsed["operationsAddress"])
            elif "nodes" in parsed and isinstance(parsed["nodes"], list):
                stub_state.mode = "cluster"
                new_nodes: list[dict[str, str | int]] = []
                for idx, entry in enumerate(parsed["nodes"], start=1):
                    if isinstance(entry, dict):
                        new_nodes.append(
                            {
                                "nodeId": idx,
                                "brokerAddress": str(entry["brokerAddress"]),
                                "operationsAddress": str(entry["operationsAddress"]),
                            }
                        )
                if new_nodes:
                    stub_state.nodes = new_nodes
                    stub_state.broker_address = str(new_nodes[0]["brokerAddress"])
                    stub_state.operations_address = str(new_nodes[0]["operationsAddress"])
            return httpx.Response(
                200,
                json={
                    "mode": stub_state.mode,
                    "brokerAddress": stub_state.broker_address,
                    "operationsAddress": stub_state.operations_address,
                    "nodes": stub_state.nodes,
                    "probe": {"healthy": True, "nodes": []},
                },
                request=request,
            )
        if request.url.path == "/internal/v1/broker-config" and request.method == "GET":
            stub_state.get_count += 1
            return httpx.Response(
                200,
                json={
                    "mode": stub_state.mode,
                    "brokerAddress": stub_state.broker_address,
                    "operationsAddress": stub_state.operations_address,
                    "nodes": stub_state.nodes,
                    "probe": None,
                },
                request=request,
            )
        if (
            request.url.path == "/internal/v1/broker-config/recover-owner"
            and request.method == "POST"
        ):
            return httpx.Response(
                200,
                json={
                    "ownerEpoch": 5,
                    "ownerInstanceId": "orch-process-recovered",
                    "config": {
                        "mode": stub_state.mode,
                        "brokerAddress": stub_state.broker_address,
                        "operationsAddress": stub_state.operations_address,
                        "nodes": stub_state.nodes,
                        "probe": None,
                    },
                },
                request=request,
            )
        return httpx.Response(404, json={}, request=request)

    with (
        GatewayTestClientBuilder()
        .with_broker_probe_loopback_host("host.docker.internal")
        .with_local_auth_fallback_dir(path=auth_dir)
        .with_handler(handler)
        .build_client()
    ) as broker_client:
        saved = broker_client.post(
            "/diagnostics/console/broker",
            json={
                "mode": "single_node",
                "broker_address": listeners[0],
                "quorum_size": 1,
                "fencing_epoch": 1,
                "operations_address": listeners[1],
            },
        )
        assert saved.status_code == 200
        saved_body = saved.json()
        assert saved_body["orchestration_sync_status"] == "synced"
        assert saved_body["broker_address"] == listeners[0]
        assert saved_body["operations_address"] == listeners[1]
        assert saved_body["nodes"][0]["broker_address"] == listeners[0]
        assert saved_body["nodes"][0]["operations_address"] == listeners[1]
        assert "TCP probe: 1/1 nodes healthy" in saved_body["last_probe_detail"]
        assert "sync=synced" in saved_body["last_probe_detail"]
        assert "readback=matched" in saved_body["last_probe_detail"]
        assert stub_state.put_count == 1
        assert stub_state.get_count == 1
        assert stub_state.broker_address == listeners[0]
        assert stub_state.operations_address == listeners[1]
        assert probe_addresses[:2] == [
            ("host.docker.internal", int(listeners[0].rsplit(":", maxsplit=1)[1])),
            ("host.docker.internal", int(listeners[1].rsplit(":", maxsplit=1)[1])),
        ]
        assert all(h == "Bearer secret-op-token" for h in stub_state.seen_auth_headers)

        probed = broker_client.post("/diagnostics/console/broker/probe").json()
        assert "TCP probe: 1/1 nodes healthy" in probed["last_probe_detail"]
        assert "readback=matched" in probed["last_probe_detail"]
        assert stub_state.get_count == 2

        recovered = broker_client.post("/diagnostics/console/broker/recover-owner")
        assert recovered.status_code == 200
        recovered_body = recovered.json()
        assert recovered_body["fencing_epoch"] == 5
        assert recovered_body["orchestration_sync_status"] == "owner-recovered (epoch=#5)"

        stub_state.broker_address = "127.0.0.1:19999"
        drifted = broker_client.get("/diagnostics/console/broker").json()
        assert "readback=drift" in drifted["last_probe_detail"]

        dead_addr = _free_address()
        cluster_saved = broker_client.post(
            "/diagnostics/console/broker",
            json={
                "mode": "cluster",
                "broker_address": listeners[0],
                "operations_address": listeners[1],
                "cluster_nodes": [
                    {
                        "node_id": 1,
                        "broker_address": listeners[0],
                        "operations_address": listeners[1],
                    },
                    {
                        "node_id": 2,
                        "broker_address": listeners[2],
                        "operations_address": listeners[3],
                    },
                    {
                        "node_id": 3,
                        "broker_address": dead_addr,
                        "operations_address": dead_addr,
                    },
                ],
                "quorum_size": 2,
                "fencing_epoch": 3,
            },
        )
        assert cluster_saved.status_code == 200
        cluster_body = cluster_saved.json()
        assert cluster_body["orchestration_sync_status"] == "synced"
        assert [node["broker_address"] for node in cluster_body["nodes"]] == [
            listeners[0],
            listeners[2],
            dead_addr,
        ]
        assert [node["operations_address"] for node in cluster_body["nodes"]] == [
            listeners[1],
            listeners[3],
            dead_addr,
        ]
        assert stub_state.nodes == [
            {
                "nodeId": 1,
                "brokerAddress": listeners[0],
                "operationsAddress": listeners[1],
            },
            {
                "nodeId": 2,
                "brokerAddress": listeners[2],
                "operationsAddress": listeners[3],
            },
            {
                "nodeId": 3,
                "brokerAddress": dead_addr,
                "operationsAddress": dead_addr,
            },
        ]
        assert "TCP probe: 2/3 nodes healthy" in cluster_body["last_probe_detail"]
        assert "readback=matched (cluster" in cluster_body["last_probe_detail"]

        stub_state.status_code = 503
        errored = broker_client.post("/diagnostics/console/broker/probe").json()
        assert "readback=failed: HTTP 503" in errored["last_probe_detail"]

        stub_state.unreachable = True
        unreachable = broker_client.post("/diagnostics/console/broker/probe").json()
        assert "readback=unreachable" in unreachable["last_probe_detail"]


def _write_fake_cli(directory: Path, name: str, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / name
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_cli_detection_registration_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    agy_script = _write_fake_cli(tmp_path / "custom", "agy", "echo agy")
    claude_script = _write_fake_cli(tmp_path / "custom", "claude", "echo claude")
    runner_config: dict[str, str | None] = {
        "codex_path": None,
        "agy_path": None,
        "claude_path": None,
    }
    runner_down = False

    def handler(request: httpx.Request) -> httpx.Response:
        if runner_down:
            raise httpx.ConnectError("runner unavailable", request=request)
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            payload = json.loads(request.content)
            runner_config["codex_path"] = payload.get("codex_path")
            runner_config["agy_path"] = payload.get("agy_path")
            runner_config["claude_path"] = payload.get("claude_path")
            return httpx.Response(200, json=runner_config)
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            agy_override = request.url.params.get("agy_path") or runner_config["agy_path"]
            agy_valid = agy_override is not None
            claude_override = request.url.params.get("claude_path") or runner_config["claude_path"]
            claude_valid = claude_override is not None
            return httpx.Response(
                200,
                json={
                    "tools": [
                        {
                            "tool": "codex",
                            "display_name": "Codex CLI",
                            "configured_path": None,
                            "effective_path": "/opt/homebrew/bin/codex",
                            "source": "path",
                            "detected_candidates": ["/opt/homebrew/bin/codex"],
                            "executable_valid": True,
                            "version": "codex-cli 9.9.9",
                            "login_state": "logged_in",
                            "login_detail": "Logged in using ChatGPT",
                            "json_stream_mode": "codex exec --json",
                            "notes": [],
                        },
                        {
                            "tool": "agy",
                            "display_name": "Antigravity CLI (agy)",
                            "configured_path": agy_override,
                            "effective_path": agy_override,
                            "source": "configured" if agy_valid else "not_found",
                            "detected_candidates": [agy_override] if agy_override else [],
                            "executable_valid": agy_valid,
                            "version": None,
                            "login_state": "unknown",
                            "login_detail": "ok" if agy_valid else "not found",
                            "json_stream_mode": "agy --output-format stream-json",
                            "notes": [],
                        },
                        {
                            "tool": "claude",
                            "display_name": "Claude Code CLI (claude)",
                            "configured_path": claude_override,
                            "effective_path": claude_override,
                            "source": "configured" if claude_valid else "not_found",
                            "detected_candidates": [claude_override] if claude_override else [],
                            "executable_valid": claude_valid,
                            "version": "2.1.333 (Claude Code)" if claude_valid else None,
                            "login_state": "logged_in" if claude_valid else "unknown",
                            "login_detail": "claude.ai (max)" if claude_valid else "not found",
                            "json_stream_mode": "claude -p --output-format stream-json --verbose",
                            "notes": [],
                        },
                    ],
                    "detected_at_ms": 1700000000000,
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(
        handler=handler,
        runner_config_handler=handler,
    ) as test_client:
        detected = test_client.get("/diagnostics/console/cli").json()
        tools = {item["tool"]: item for item in detected["tools"]}
        assert tools["codex"]["source"] == "path"
        assert tools["codex"]["effective_path"] == "/opt/homebrew/bin/codex"
        assert tools["codex"]["version"] == "codex-cli 9.9.9"
        assert tools["codex"]["login_state"] == "logged_in"
        assert "--json" in tools["codex"]["json_stream_mode"]
        assert tools["agy"]["source"] == "not_found"
        assert tools["agy"]["executable_valid"] is False
        assert "stream-json" in tools["agy"]["json_stream_mode"]
        assert tools["claude"]["source"] == "not_found"
        assert "stream-json" in tools["claude"]["json_stream_mode"]

        registered = test_client.post(
            "/diagnostics/console/cli/path",
            json={"tool": "agy", "path": str(agy_script)},
        )
        assert registered.status_code == 200
        assert runner_config["agy_path"] == str(agy_script)
        agy = {item["tool"]: item for item in registered.json()["tools"]}["agy"]
        assert agy["source"] == "configured"
        assert agy["configured_path"] == str(agy_script)
        assert agy["login_state"] == "unknown"

        registered_claude = test_client.post(
            "/diagnostics/console/cli/path",
            json={"tool": "claude", "path": str(claude_script)},
        )
        assert registered_claude.status_code == 200
        assert runner_config["claude_path"] == str(claude_script)
        claude = {item["tool"]: item for item in registered_claude.json()["tools"]}["claude"]
        assert claude["source"] == "configured"
        assert claude["configured_path"] == str(claude_script)
        assert claude["login_state"] == "logged_in"

        persisted = test_client.get("/diagnostics/console/cli").json()
        persisted_by_tool = {i["tool"]: i for i in persisted["tools"]}
        assert persisted_by_tool["agy"]["configured_path"] == str(agy_script)
        assert persisted_by_tool["claude"]["configured_path"] == str(claude_script)

        for bad_path in ("relative/agy", str(tmp_path / "missing"), str(tmp_path)):
            rejected = test_client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "agy", "path": bad_path},
            )
            assert rejected.status_code == 422, bad_path
        unknown = test_client.post(
            "/diagnostics/console/cli/path",
            json={"tool": "unknown_cli", "path": None},
        )
        assert unknown.status_code == 422

        cleared = test_client.post(
            "/diagnostics/console/cli/path", json={"tool": "agy", "path": ""}
        )
        cleared_agy = {i["tool"]: i for i in cleared.json()["tools"]}["agy"]
        assert cleared_agy["configured_path"] is None
        assert cleared_agy["source"] == "not_found"

        cleared_claude = test_client.post(
            "/diagnostics/console/cli/path", json={"tool": "claude", "path": ""}
        )
        cleared_claude_tool = {i["tool"]: i for i in cleared_claude.json()["tools"]}["claude"]
        assert cleared_claude_tool["configured_path"] is None
        assert cleared_claude_tool["source"] == "not_found"

        runner_down = True
        degraded = test_client.get("/diagnostics/console/cli")
        assert degraded.status_code == 200
        degraded_tools = {i["tool"]: i for i in degraded.json()["tools"]}
        assert degraded_tools["codex"]["executable_valid"] is False
        assert degraded_tools["claude"]["executable_valid"] is False
        assert "stream-json" in degraded_tools["claude"]["json_stream_mode"]
        assert any("Runner" in note for note in degraded_tools["codex"]["notes"])


def test_cli_quota_proxies_runner_and_degrades_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    codex_bin = _write_fake_cli(tmp_path / "bin", "codex", "exit 0")
    claude_bin = _write_fake_cli(tmp_path / "bin", "claude", "exit 0")
    quota_queries: list[dict[str, str]] = []
    mode = "available"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            return httpx.Response(200, json=json.loads(request.content))
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(
                200,
                json={"tools": [], "detected_at_ms": 1700000000000},
            )
        if request.method == "GET" and request.url.path == "/v1/cli/quotas":
            quota_queries.append(dict(request.url.params))
            if mode == "unreachable":
                raise httpx.ConnectError("runner unavailable", request=request)
            if mode == "codex_unavailable":
                # Deliberately omits "claude" and "nearing_exhaustion" for roll-forward compatibility.
                return httpx.Response(
                    200,
                    json={
                        "codex_state": "unavailable",
                        "primary": None,
                        "secondary": None,
                        "antigravity": {
                            "state": "available",
                            "windows": [
                                {
                                    "group": "gemini",
                                    "duration_minutes": 300,
                                    "remaining_fraction": 0.5,
                                    "resets_at_sec": None,
                                }
                            ],
                        },
                        "observed_at_ms": 1700000001000,
                    },
                )
            if mode == "invalid_nearing_exhaustion":
                return httpx.Response(
                    200,
                    json={
                        "codex_state": "available",
                        "primary": {
                            "used_percent": 50,
                            "duration_minutes": 300,
                            "resets_at_sec": 1795200000,
                            "nearing_exhaustion": "yes",
                        },
                        "secondary": None,
                        "antigravity": {"state": "not_configured", "windows": []},
                        "claude": {"state": "not_configured", "windows": []},
                        "observed_at_ms": 1700000002000,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "codex_state": "available",
                    "primary": {
                        "used_percent": 100,
                        "duration_minutes": 300,
                        "resets_at_sec": 1795200000,
                        "nearing_exhaustion": True,
                    },
                    "secondary": {
                        "used_percent": 24,
                        "duration_minutes": 10080,
                        "resets_at_sec": None,
                        "nearing_exhaustion": False,
                    },
                    "antigravity": {
                        "state": "available",
                        "windows": [
                            {
                                "group": "gemini",
                                "duration_minutes": 300,
                                "remaining_fraction": 1,
                                "resets_at_sec": None,
                                "nearing_exhaustion": False,
                            },
                            {
                                "group": "gemini",
                                "duration_minutes": 10080,
                                "remaining_fraction": 0.003,
                                "resets_at_sec": 1795572307,
                                "nearing_exhaustion": True,
                            },
                            {
                                "group": "claude_gpt_oss",
                                "duration_minutes": 300,
                                "remaining_fraction": None,
                                "resets_at_sec": None,
                                "nearing_exhaustion": False,
                            },
                            {
                                "group": "claude_gpt_oss",
                                "duration_minutes": 10080,
                                "remaining_fraction": 0,
                                "resets_at_sec": None,
                                "nearing_exhaustion": True,
                            },
                        ],
                    },
                    "claude": {
                        "state": "available",
                        "windows": [
                            {
                                "bucket": "all_models",
                                "duration_minutes": 300,
                                "used_percent": 2,
                                "resets_at_sec": 1796155740,
                                "nearing_exhaustion": False,
                            },
                            {
                                "bucket": "all_models",
                                "duration_minutes": 10080,
                                "used_percent": 7,
                                "resets_at_sec": 1796670000,
                                "nearing_exhaustion": False,
                            },
                            {
                                "bucket": "fable",
                                "duration_minutes": 10080,
                                "used_percent": 96,
                                "resets_at_sec": 1796670000,
                                "nearing_exhaustion": True,
                            },
                        ],
                    },
                    "observed_at_ms": 1700000000000,
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    path = "/diagnostics/console/cli/quotas"
    with _runner_client(
        handler=handler,
        runner_config_handler=handler,
    ) as test_client:
        assert (
            test_client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "codex", "path": str(codex_bin)},
            ).status_code
            == 200
        )
        assert (
            test_client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "claude", "path": str(claude_bin)},
            ).status_code
            == 200
        )
        assert test_client.get(path, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403

        response = test_client.get(path)
        assert response.status_code == 200
        assert quota_queries[-1] == {
            "codex_path": str(codex_bin),
            "claude_path": str(claude_bin),
        }
        data = response.json()
        assert data["codex_state"] == "available"
        assert data["primary"] == {
            "used_percent": 100,
            "duration_minutes": 300,
            "resets_at_sec": 1795200000,
            "nearing_exhaustion": True,
        }
        assert len(data["antigravity"]["windows"]) == 4
        assert [w["nearing_exhaustion"] for w in data["antigravity"]["windows"]] == [
            False,
            True,
            False,
            True,
        ]
        assert data["claude"] == {
            "state": "available",
            "windows": [
                {
                    "bucket": "all_models",
                    "duration_minutes": 300,
                    "used_percent": 2,
                    "resets_at_sec": 1796155740,
                    "nearing_exhaustion": False,
                },
                {
                    "bucket": "all_models",
                    "duration_minutes": 10080,
                    "used_percent": 7,
                    "resets_at_sec": 1796670000,
                    "nearing_exhaustion": False,
                },
                {
                    "bucket": "fable",
                    "duration_minutes": 10080,
                    "used_percent": 96,
                    "resets_at_sec": 1796670000,
                    "nearing_exhaustion": True,
                },
            ],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": None,
        }

        mode = "codex_unavailable"
        unavailable = test_client.get(path).json()
        assert unavailable["codex_state"] == "unavailable"
        assert unavailable["primary"] is None
        assert unavailable["antigravity"]["windows"] == [
            {
                "group": "gemini",
                "duration_minutes": 300,
                "remaining_fraction": 0.5,
                "resets_at_sec": None,
                "nearing_exhaustion": False,
            }
        ]
        assert unavailable["claude"] is None

        mode = "invalid_nearing_exhaustion"
        invalid_res = test_client.get(path)
        assert invalid_res.status_code == 200
        assert invalid_res.json()["codex_state"] == "unavailable"
        assert invalid_res.json()["codex_issue"] == "invalid"
        assert invalid_res.json()["antigravity"] == {
            "state": "not_configured",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": None,
        }
        assert invalid_res.json()["claude"] == {
            "state": "not_configured",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": None,
        }

        mode = "unreachable"
        down_res = test_client.get(path)
        assert down_res.status_code == 200
        assert down_res.json()["codex_state"] == "unavailable"
        assert down_res.json()["antigravity"] == {
            "state": "unavailable",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": "error",
        }
        assert down_res.json()["claude"] == {
            "state": "unavailable",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
            "issue": "error",
        }


def test_console_item_metadata_parent_mode_partial_update_and_startup_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Upgrade pre-0003 PostgreSQL tables idempotently and preserve parent_item_id and execution_mode."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with IsolatedPostgresSchema() as pg_schema:
        pg_schema.execute_sync(
            sql="""
            CREATE TABLE console_item_metadata (
                item_kind VARCHAR(32) NOT NULL,
                item_id VARCHAR(200) NOT NULL,
                workspace_id VARCHAR(160),
                custom_title VARCHAR(255),
                is_favorite BOOLEAN NOT NULL,
                is_deleted BOOLEAN NOT NULL,
                updated_at_ms BIGINT NOT NULL,
                PRIMARY KEY (item_kind, item_id)
            )
            """
        )
        pg_schema.execute_sync(
            sql="""
            INSERT INTO console_item_metadata (
                item_kind, item_id, workspace_id, custom_title,
                is_favorite, is_deleted, updated_at_ms
            ) VALUES
                ('thread', 'legacy-1', 'ws-legacy', 'Legacy Room', FALSE, FALSE, 1700000000000),
                ('thread', 'legacy-deleted', 'ws-legacy', 'Tombstone', FALSE, TRUE, 1700000000001)
            """
        )

        db_url = pg_schema.database_url
        with GatewayTestClientBuilder().with_database_url(db_url).build_client() as migrated_client:
            initial = migrated_client.get("/diagnostics/console/item-metadata")
            assert initial.status_code == 200
            legacy_items = initial.json()["items"]
            assert len(legacy_items) == 1
            assert legacy_items[0]["item_id"] == "legacy-1"
            assert legacy_items[0]["parent_item_id"] is None
            assert legacy_items[0]["execution_mode"] is None
            assert "is_deleted" not in legacy_items[0]

            invalid_kind = migrated_client.post(
                "/diagnostics/console/item-metadata",
                json={"item_kind": "unknown_kind", "item_id": "x"},
            )
            assert invalid_kind.status_code == 422

            created = migrated_client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "dag",
                    "item_id": "dag-child-1",
                    "workspace_id": "ws-1",
                    "custom_title": "캐시 경계 리팩토링 계획",
                    "parent_item_id": "disc-parent-1",
                    "execution_mode": "dag",
                },
            )
            assert created.status_code == 200
            child_row = next(
                item for item in created.json()["items"] if item["item_id"] == "dag-child-1"
            )
            assert child_row["parent_item_id"] == "disc-parent-1"
            assert child_row["execution_mode"] == "dag"
            assert child_row["is_favorite"] is False

            # Subsequent partial update with parent_item_id=None preserves parent and execution_mode.
            favorited = migrated_client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "dag",
                    "item_id": "dag-child-1",
                    "is_favorite": True,
                    "parent_item_id": None,
                },
            )
            assert favorited.status_code == 200
            fav_row = next(
                item for item in favorited.json()["items"] if item["item_id"] == "dag-child-1"
            )
            assert fav_row["is_favorite"] is True
            assert fav_row["parent_item_id"] == "disc-parent-1"
            assert fav_row["execution_mode"] == "dag"
            assert fav_row["custom_title"] == "캐시 경계 리팩토링 계획"

            invalid_mode = migrated_client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "dag",
                    "item_id": "dag-child-1",
                    "execution_mode": "unsupported_mode",
                },
            )
            assert invalid_mode.status_code == 422

        # Simulated Gateway restart against the already-migrated database succeeds idempotently.
        with (
            GatewayTestClientBuilder().with_database_url(db_url).build_client() as restarted_client
        ):
            reloaded = restarted_client.get("/diagnostics/console/item-metadata")
            assert reloaded.status_code == 200
            reloaded_child = next(
                item for item in reloaded.json()["items"] if item["item_id"] == "dag-child-1"
            )
            assert reloaded_child["parent_item_id"] == "disc-parent-1"
            assert reloaded_child["execution_mode"] == "dag"
            assert reloaded_child["is_favorite"] is True


def test_mcp_connections_and_catalog_are_purely_dynamic(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    empty_resp = client.get("/diagnostics/console/mcp-connections")
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["codex_servers"] == []
    assert empty_data["antigravity_servers"] == []
    assert empty_data["catalog"] == []

    # 1. Codex config.toml entry
    codex_dir = fake_home / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "config.toml").write_text(
        '[mcp_servers.alpha_tool]\nurl = "https://alpha.example.test/mcp"\ndescription = "Alpha Dynamic MCP"\n',
        encoding="utf-8",
    )

    # 2. Antigravity plugin with plugin.json + mcp_config.json
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "beta-suite"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(
            {
                "name": "beta-suite",
                "displayName": "Beta Suite Plugin",
                "description": "Dynamic Beta plugin description from manifest",
            }
        ),
        encoding="utf-8",
    )
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "beta-suite": {
                        "command": "/usr/local/bin/beta-mcp",
                        "args": ["serve", "--stdio"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # 3. Antigravity schema directory without hardcoding
    schema_dir = fake_home / ".gemini" / "antigravity" / "mcp" / "gamma_gamma"
    schema_dir.mkdir(parents=True)
    (schema_dir / "gamma_query.json").write_text(
        json.dumps(
            {
                "name": "gamma_query",
                "description": "Query dynamic gamma metrics.",
            }
        ),
        encoding="utf-8",
    )

    populated = client.get("/diagnostics/console/mcp-connections")
    assert populated.status_code == 200
    body = populated.json()

    assert [s["id"] for s in body["codex_servers"]] == ["alpha_tool"]
    assert body["codex_servers"][0]["description"] == "Alpha Dynamic MCP"
    assert body["codex_servers"][0]["endpoint"] == "https://alpha.example.test/mcp"

    agy_by_id = {s["id"]: s for s in body["antigravity_servers"]}
    assert set(agy_by_id.keys()) == {"beta-suite", "gamma"}
    assert agy_by_id["beta-suite"]["name"] == "Beta Suite Plugin"
    assert agy_by_id["beta-suite"]["description"] == "Dynamic Beta plugin description from manifest"
    assert agy_by_id["beta-suite"]["endpoint"] == "/usr/local/bin/beta-mcp serve --stdio"
    assert "Query dynamic gamma metrics." in agy_by_id["gamma"]["description"]

    catalog_by_id = {c["id"]: c for c in body["catalog"]}
    assert set(catalog_by_id.keys()) == {"alpha_tool", "beta-suite", "gamma"}
    assert catalog_by_id["alpha_tool"]["connected_codex"] is True
    assert catalog_by_id["alpha_tool"]["connected_antigravity"] is False
    assert catalog_by_id["beta-suite"]["connected_codex"] is False
    assert catalog_by_id["beta-suite"]["connected_antigravity"] is True


def _parse_sse_frames(*, raw_text: str) -> list[tuple[str, str]]:
    """Parse SSE event/data pairs from a raw text/event-stream body."""
    frames: list[tuple[str, str]] = []
    event_name = ""
    data_lines: list[str] = []
    for line in raw_text.splitlines():
        if not line:
            if data_lines:
                frames.append((event_name, "\n".join(data_lines)))
            event_name = ""
            data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line.partition(":")[2].strip()
        elif line.startswith("data:"):
            data_lines.append(line.partition(":")[2].strip())
    if data_lines:
        frames.append((event_name, "\n".join(data_lines)))
    return frames


def test_chat_stream_emits_live_cli_events_and_persists_final_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Proxy Runner SSE frames (started, cli_event, keepalive, final) and persist turn."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    project_dir = tmp_path / "stream-project"
    project_dir.mkdir()
    codex = _write_fake_cli(tmp_path / "stream-bin", "codex", "exit 0")
    captured_stream_bodies: list[dict[str, str | bool | int | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            return httpx.Response(200, json=json.loads(request.content))
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(200, json={"tools": [], "detected_at_ms": 1700000000000})
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            body = json.loads(request.content)
            captured_stream_bodies.append(body)
            final_payload = _runner_run_response(
                run_id=body["run_id"],
                provider=body["provider"],
                model_id=body["model_id"],
                effect=body["effect"],
                workspace_bound=True,
                execution_status="completed",
                reply="Streamed evidence-backed debate reply.",
                reasoning_summary="Compared repository files with web benchmarks.",
                events=[
                    {
                        "sequence": 1,
                        "event_type": "turn.completed",
                        "item_type": None,
                        "status": "completed",
                    }
                ],
            )
            sse_chunks = (
                "event: started\ndata: "
                + json.dumps(
                    {
                        "run_id": body["run_id"],
                        "provider": "codex",
                        "model_id": "gpt-6.2-sol",
                        "effect": "high",
                        "workspace_bound": True,
                        "web_search_enabled": True,
                    }
                )
                + "\n\n"
                + ": keepalive\n\n"
                + "event: cli_event\ndata: "
                + json.dumps(
                    {
                        "sequence": 1,
                        "event_type": "item.started",
                        "item_type": "command_execution",
                        "status": "in_progress",
                        "action_kind": "files",
                        "action_label": "프로젝트 파일 확인 중",
                        "detail": "ls -la README.md",
                        "reasoning_summary": None,
                        "text_preview": None,
                    }
                )
                + "\n\n"
                + "event: cli_event\ndata: "
                + json.dumps(
                    {
                        "sequence": 2,
                        "event_type": "item.started",
                        "item_type": "web_search",
                        "status": "in_progress",
                        "action_kind": "search",
                        "action_label": "웹 검색 중",
                        "detail": "heterarchy consensus design",
                        "reasoning_summary": None,
                        "text_preview": None,
                    }
                )
                + "\n\n"
                + "event: cli_event\ndata: "
                + json.dumps(
                    {
                        "sequence": 3,
                        "event_type": "item.completed",
                        "item_type": "reasoning",
                        "status": "completed",
                        "action_kind": "thinking",
                        "action_label": "추론 정리 중",
                        "detail": None,
                        "reasoning_summary": "Compared repository files with web benchmarks.",
                        "text_preview": None,
                    }
                )
                + "\n\n"
                + "event: cli_event\ndata: "
                + json.dumps(
                    {
                        "sequence": 4,
                        "event_type": "item.completed",
                        "item_type": "agent_message",
                        "status": "completed",
                        "action_kind": "writing",
                        "action_label": "발언 작성 중",
                        "detail": None,
                        "reasoning_summary": None,
                        "text_preview": "Streamed evidence-backed debate reply.",
                    }
                )
                + "\n\n"
                + f"event: final\ndata: {json.dumps(final_payload)}\n\n"
            )
            return httpx.Response(
                200,
                content=sse_chunks.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(
        handler=handler,
        runner_config_handler=handler,
    ) as test_client:
        rejected = test_client.post(
            "/diagnostics/console/chat/stream",
            json={"thread_id": "stream-untrusted", "message": "Hi", "workspace_id": None},
            headers={"Origin": "https://attacker.example"},
        )
        assert rejected.status_code == 403

        assert (
            test_client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "codex", "path": str(codex)},
            ).status_code
            == 200
        )

        response = test_client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "stream-debate-1",
                "workspace_name": "stream-project",
                "workspace_path": str(project_dir),
                "message": "Inspect files and web evidence",
                "model_id": "gpt-6.2-sol",
                "provider": "codex",
                "effect": "high",
                "enable_web_search": True,
                "workspace_id": None,
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert ": keepalive\n\n" in response.text
        assert (
            Path(str(captured_stream_bodies[0]["workspace_path"])).resolve()
            == project_dir.resolve()
        )
        assert captured_stream_bodies[0]["binary_override"] == str(codex)

        frames = _parse_sse_frames(raw_text=response.text)
        event_names = [name for name, _ in frames]
        assert event_names[0] == "started"
        assert event_names[-1] == "final"
        assert "cli_event" in event_names

        started_payload = json.loads(frames[0][1])
        assert started_payload["thread_id"] == "stream-debate-1"
        assert started_payload["workspace_bound"] is True
        assert started_payload["web_search_enabled"] is True

        live_events = [json.loads(data) for name, data in frames if name == "cli_event"]
        action_kinds = [ev["action_kind"] for ev in live_events]
        assert action_kinds == ["files", "search", "thinking", "writing"]
        assert live_events[1]["detail"] == "heterarchy consensus design"
        assert (
            live_events[2]["reasoning_summary"] == "Compared repository files with web benchmarks."
        )

        final_payload = json.loads(frames[-1][1])
        assert final_payload["execution_status"] == "completed"
        assert final_payload["reply"] == "Streamed evidence-backed debate reply."
        assert (
            final_payload["reasoning_summary"] == "Compared repository files with web benchmarks."
        )
        assert len(final_payload["messages"]) == 2

        persisted = test_client.get("/diagnostics/console/chat/stream-debate-1")
        assert persisted.status_code == 200
        assert (
            persisted.json()["messages"][-1]["content"] == "Streamed evidence-backed debate reply."
        )


def test_console_projects_crud_persistence_and_validation(
    client: TestClient,
    tmp_path: Path,
) -> None:
    """Persist, deduplicate, and delete local Console projects while validating paths."""
    initial = client.get("/diagnostics/console/projects")
    assert initial.status_code == 200
    assert initial.json()["projects"] == []

    project_a = tmp_path / "alpha-repo"
    project_b = tmp_path / "beta-repo"
    project_a.mkdir()
    project_b.mkdir()

    created_a = client.post(
        "/diagnostics/console/projects",
        json={"display_name": "Alpha Repo", "host_path": f"{project_a}/"},
    )
    assert created_a.status_code == 200
    projects_a = created_a.json()["projects"]
    assert len(projects_a) == 1
    alpha_id = projects_a[0]["project_id"]
    assert projects_a[0]["display_name"] == "Alpha Repo"
    assert projects_a[0]["host_path"] == str(project_a)

    # Re-registering the same normalized path updates display_name in place without duplicates
    renamed_a = client.post(
        "/diagnostics/console/projects",
        json={"display_name": "Alpha Renamed", "host_path": str(project_a)},
    )
    assert renamed_a.status_code == 200
    assert len(renamed_a.json()["projects"]) == 1
    assert renamed_a.json()["projects"][0]["project_id"] == alpha_id
    assert renamed_a.json()["projects"][0]["display_name"] == "Alpha Renamed"

    created_b = client.post(
        "/diagnostics/console/projects",
        json={
            "project_id": "11111111-1111-4111-8111-111111111111",
            "display_name": "Beta Repo",
            "host_path": str(project_b),
        },
    )
    assert created_b.status_code == 200
    assert [p["display_name"] for p in created_b.json()["projects"]] == [
        "Beta Repo",
        "Alpha Renamed",
    ]

    deleted = client.delete(f"/diagnostics/console/projects/{alpha_id}")
    assert deleted.status_code == 200
    assert [p["display_name"] for p in deleted.json()["projects"]] == ["Beta Repo"]

    for bad_payload in (
        {"display_name": "Rel", "host_path": "relative/path"},
        {"display_name": "Bad", "host_path": f"{project_a}\npath"},
        {"display_name": "   ", "host_path": str(project_a)},
        {
            "project_id": "00000000-0000-0000-0000-000000000000",
            "display_name": "Nil",
            "host_path": str(project_a),
        },
    ):
        bad = client.post("/diagnostics/console/projects", json=bad_payload)
        assert bad.status_code == 422


def test_console_projects_batch_delete_hard_deletes_rows_and_allows_readd(
    client: TestClient,
    tmp_path: Path,
) -> None:
    """Batch delete hard-deletes local projects and metadata without tombstones and allows re-add."""
    repo_one = tmp_path / "repo-one"
    repo_two = tmp_path / "repo-two"
    repo_one.mkdir()
    repo_two.mkdir()

    r1 = client.post(
        "/diagnostics/console/projects",
        json={
            "project_id": "22222222-2222-4222-8222-222222222222",
            "display_name": "Repo One",
            "host_path": str(repo_one),
        },
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/diagnostics/console/projects",
        json={
            "project_id": "33333333-3333-4333-8333-333333333333",
            "display_name": "Repo Two",
            "host_path": str(repo_two),
        },
    )
    assert r2.status_code == 200

    # Seed metadata on Repo One and confirm batch-delete hard-deletes both project and metadata
    meta_seed = client.post(
        "/diagnostics/console/item-metadata",
        json={
            "item_kind": "workspace",
            "item_id": "22222222-2222-4222-8222-222222222222",
            "custom_title": "Pinned Repo One",
            "is_favorite": True,
        },
    )
    assert meta_seed.status_code == 200

    # Batch-delete Repo One + external workspace IDs cleanly without tombstones
    batch = client.post(
        "/diagnostics/console/projects/batch-delete",
        json={
            "project_ids": [
                " 22222222-2222-4222-8222-222222222222 ",
                "scope-dag-ab-1",
                "scope-dag-ab-2",
                "scope-dag-ab-1",
            ]
        },
    )
    assert batch.status_code == 200
    body = batch.json()
    assert [p["project_id"] for p in body["projects"]] == ["33333333-3333-4333-8333-333333333333"]
    assert "hidden_workspace_ids" not in body

    meta_items = client.get("/diagnostics/console/item-metadata").json()["items"]
    assert all(item["item_id"] != "22222222-2222-4222-8222-222222222222" for item in meta_items)

    # Re-registering deleted local Repo One works cleanly without tombstone state
    readded = client.post(
        "/diagnostics/console/projects",
        json={
            "project_id": "22222222-2222-4222-8222-222222222222",
            "display_name": "Repo One",
            "host_path": str(repo_one),
        },
    )
    assert readded.status_code == 200
    assert {p["project_id"] for p in readded.json()["projects"]} == {
        "22222222-2222-4222-8222-222222222222",
        "33333333-3333-4333-8333-333333333333",
    }

    # Validation boundaries reject empty list or blank/control entries
    assert (
        client.post(
            "/diagnostics/console/projects/batch-delete", json={"project_ids": []}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/diagnostics/console/projects/batch-delete", json={"project_ids": ["   "]}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/diagnostics/console/projects/batch-delete",
            json={"project_ids": ["bad\nworkspace"]},
        ).status_code
        == 422
    )


def test_console_projects_rejects_host_path_change_and_cross_row_conflict_with_409(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject S1-6 host_path mutation on existing project_id and cross-row conflicts with 409."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    path_a = tmp_path / "repo-a"
    path_b = tmp_path / "repo-b"
    path_c = tmp_path / "repo-c"
    path_a.mkdir()
    path_b.mkdir()
    path_c.mkdir()
    id_a = "44444444-4444-4444-8444-444444444444"
    id_b = "55555555-5555-4555-8555-555555555555"
    remote_calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        remote_calls.append((request.method, request.url.path))
        return httpx.Response(404, json={"detail": "not found"})

    with _runner_client(
        handler=handler,
        runner_config_handler=None,
    ) as test_client:
        created_a = test_client.post(
            "/diagnostics/console/projects",
            json={"project_id": id_a, "display_name": "Repo A", "host_path": str(path_a)},
        )
        assert created_a.status_code == 200
        assert set(created_a.json()) == {"projects"}

        created_b = test_client.post(
            "/diagnostics/console/projects",
            json={"project_id": id_b, "display_name": "Repo B", "host_path": str(path_b)},
        )
        assert created_b.status_code == 200

        remote_calls.clear()
        # S1-6: changing host_path for an existing project_id must fail with 409 and 0 remote calls
        relocate = test_client.post(
            "/diagnostics/console/projects",
            json={"project_id": id_a, "display_name": "Repo A Moved", "host_path": str(path_c)},
        )
        assert relocate.status_code == 409
        assert remote_calls == []

        # S1-3: explicit project_id and host_path pointing to two different existing rows -> 409
        cross_row = test_client.post(
            "/diagnostics/console/projects",
            json={"project_id": id_a, "display_name": "Cross", "host_path": str(path_b)},
        )
        assert cross_row.status_code == 409
        assert remote_calls == []

        listed = test_client.get("/diagnostics/console/projects")
        assert listed.status_code == 200
        by_id = {item["project_id"]: item["host_path"] for item in listed.json()["projects"]}
        assert by_id == {id_a: str(path_a), id_b: str(path_b)}


def test_discussion_bff_proxies_orchestration_harness_skills_lifecycle_and_sse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Discussion BFF proxies Orchestration SSOT, enriches skills, and relays SSE."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    skill_root = tmp_path / ".codex" / "skills"
    skill_dir = skill_root / "architecture-audit"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: architecture-audit\ndescription: Audit system boundaries\n---\nVerify ownership.",
        encoding="utf-8",
    )

    recorded_requests: list[tuple[str, str, JsonValue]] = []

    sample_harness = {
        "schemaVersion": 1,
        "harnessId": "discussion-arena",
        "version": "2026.11.1",
        "activePresetId": "architecture-critique",
        "presets": [
            {
                "id": "standard-debate",
                "displayName": "표준 3자 심층 토론",
                "description": "표준 토론",
                "defaultMaxRounds": 4,
            },
            {
                "id": "architecture-critique",
                "displayName": "아키텍처·리스크 검증",
                "description": "리스크 검증",
                "defaultMaxRounds": 3,
            },
        ],
        "defaultMaxRounds": 3,
        "system": {
            "participantPreamble": "읽기 전용 참가자",
            "untrustedTurnsGuard": "human_to_moderator 경계",
            "citationHarness": "근거 인용 필수",
            "injectedSteeringPrefix": "직접 개입 최우선",
        },
        "convergenceGate": {
            "concludedTag": "CONCLUDED",
            "continueTag": "CONTINUE_ROUND",
            "gateInstructionTemplate": "ROUND {current_round}/{max_rounds} CONCLUDED CONTINUE_ROUND",
            "finalSynthesisInstruction": "최종 결론 작성",
        },
        "initialSteps": [
            {
                "stepIndex": 0,
                "round": 1,
                "role": "a",
                "opening": True,
                "convergenceGate": False,
                "shortLabel": "A 1차",
                "title": "A 제안",
                "instruction": "설계 제안",
            }
        ],
        "adaptiveRoundSteps": [
            {
                "role": "moderator",
                "convergenceGate": True,
                "shortLabel": "게이트 {round}",
                "title": "게이트 {round}",
                "finalShortLabel": "최종 결론",
                "finalTitle": "최종 합의",
                "instruction": "판정",
            }
        ],
        "humanFollowupSteps": [
            {
                "role": "moderator",
                "convergenceGate": True,
                "shortLabel": "후속 정리",
                "title": "후속 결론",
                "instruction": "정리",
            }
        ],
        "injectedSteeringStep": {
            "role": "moderator",
            "shortLabel": "중재 스티어링",
            "title": "사용자 개입 스티어링",
            "instruction": "방향 지시",
        },
    }

    sample_models = {
        "a": {
            "id": "gpt-6.2-sol",
            "label": "Sol",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
            "assistant": None,
        },
        "moderator": {
            "id": "gpt-6.2-astra",
            "label": "Astra",
            "provider": "codex",
            "modelId": "gpt-6.2-astra",
            "effect": "high",
            "assistant": None,
        },
        "b": {
            "id": "gemini-4-hydrogen",
            "label": "Hydrogen",
            "provider": "agy",
            "modelId": "gemini-4-hydrogen",
            "effect": "high",
            "assistant": None,
        },
    }

    sample_session = {
        "sessionId": "disc-01",
        "requestId": "req-01",
        "title": "아키텍처 경계 검증",
        "goal": "아키텍처 경계 검증",
        "presetId": "architecture-critique",
        "harnessVersion": "2026.11.1",
        "status": "running",
        "workspaceId": "ws-1",
        "workspaceName": "Workspace One",
        "workspacePath": str(tmp_path),
        "models": sample_models,
        "attachedSkills": ["architecture-audit"],
        "enableWebSearch": True,
        "roundCounter": 1,
        "maxRounds": 3,
        "steps": [
            {
                "stepIndex": 0,
                "round": 1,
                "role": "a",
                "opening": True,
                "convergenceGate": False,
                "isSteering": False,
                "shortLabel": "A 1차",
                "title": "A 제안",
                "instruction": "설계 제안",
                "status": "running",
            }
        ],
        "activeStep": {
            "stepIndex": 0,
            "role": "a",
            "model": "gpt-6.2-sol",
            "label": "A 1차",
            "title": "A 제안",
            "round": 1,
        },
        "turns": [],
        "liveEvents": [],
        "unavailableMessage": None,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 1,
        "startedAtMs": 1_700_000_000_000,
        "stepStartedAtMs": 1_700_000_000_000,
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
    }

    def handle(request: httpx.Request) -> httpx.Response:
        parsed_body: JsonValue = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        recorded_requests.append((request.method, str(request.url), parsed_body))

        if request.method == "GET" and request.url.path == "/v1/discussion-harness":
            assert request.url.params.get("preset") == "architecture-critique"
            return httpx.Response(200, json=sample_harness)
        if request.method == "POST" and request.url.path == "/v1/discussions":
            return httpx.Response(201, json=sample_session)
        if request.method == "GET" and request.url.path == "/v1/discussions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        {
                            "sessionId": "disc-01",
                            "title": "아키텍처 경계 검증",
                            "goal": "아키텍처 경계 검증",
                            "presetId": "architecture-critique",
                            "status": "running",
                            "workspaceId": "ws-1",
                            "workspaceName": "Workspace One",
                            "workspacePath": str(tmp_path),
                            "models": sample_models,
                            "attachedSkills": ["architecture-audit"],
                            "roundCounter": 1,
                            "maxRounds": 3,
                            "turnCount": 0,
                            "unavailableMessage": None,
                            "stoppedByUser": False,
                            "favorite": False,
                            "revision": 1,
                            "startedAtMs": 1_700_000_000_000,
                            "stepStartedAtMs": 1_700_000_000_000,
                            "createdAtMs": 1_700_000_000_000,
                            "updatedAtMs": 1_700_000_000_000,
                        }
                    ]
                },
            )
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-01/stream":
            sse_payload = (
                f"event: snapshot\ndata: {json.dumps(sample_session)}\n\n"
                + 'event: done\ndata: {"sessionId":"disc-01","revision":2,"status":"completed"}\n\n'
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse_payload.encode("utf-8"),
            )
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-01/stop":
            stopped = dict(sample_session)
            stopped["status"] = "unavailable"
            stopped["stoppedByUser"] = True
            return httpx.Response(200, json=stopped)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-01/interventions":
            return httpx.Response(200, json=sample_session)
        if request.method == "PATCH" and request.url.path == "/v1/discussions/disc-01":
            updated = dict(sample_session)
            updated["favorite"] = True
            return httpx.Response(200, json=updated)
        if request.method == "DELETE" and request.url.path == "/v1/discussions/disc-01":
            return httpx.Response(200, json={"sessionId": "disc-01", "deleted": True})
        return httpx.Response(
            404, json={"code": "NOT_FOUND", "message": "missing", "retryable": False}
        )

    with (
        GatewayTestClientBuilder()
        .with_global_skill_roots((str(skill_root),))
        .with_handler(handle)
        .build_client()
    ) as client:
        harness_res = client.get(
            "/diagnostics/console/discussion/harness",
            params={"preset": "architecture-critique"},
        )
        assert harness_res.status_code == 200
        assert harness_res.json()["activePresetId"] == "architecture-critique"

        create_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "requestId": "req-01",
                "goal": "아키텍처 경계 검증",
                "presetId": "architecture-critique",
                "maxRounds": 3,
                "models": sample_models,
                "enableWebSearch": True,
                "attachedSkills": ["architecture-audit"],
                "workspaceId": "ws-1",
                "workspaceName": "Workspace One",
                "workspacePath": str(tmp_path),
            },
        )
        assert create_res.status_code == 201
        assert create_res.json()["sessionId"] == "disc-01"

        create_calls = [
            req
            for req in recorded_requests
            if req[0] == "POST" and req[1].endswith("/v1/discussions")
        ]
        assert len(create_calls) == 1
        sent_body = create_calls[0][2]
        assert isinstance(sent_body, dict)
        forwarded_skills = sent_body["skillInstructions"]
        assert isinstance(forwarded_skills, list) and len(forwarded_skills) == 1
        first_skill = forwarded_skills[0]
        assert isinstance(first_skill, dict)
        assert first_skill["id"] == "architecture-audit"
        assert "Verify ownership." in str(first_skill["content"])

        list_res = client.get("/diagnostics/console/discussions", params={"workspace_id": "ws-1"})
        assert list_res.status_code == 200
        assert len(list_res.json()["sessions"]) == 1

        stream_res = client.get("/diagnostics/console/discussions/disc-01/stream")
        assert stream_res.status_code == 200
        assert stream_res.headers["cache-control"] == "no-cache"
        assert "event: snapshot" in stream_res.text
        assert "event: done" in stream_res.text

        patch_res = client.patch(
            "/diagnostics/console/discussions/disc-01",
            json={"title": None, "favorite": True},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["favorite"] is True

        int_res = client.post(
            "/diagnostics/console/discussions/disc-01/interventions",
            json={"text": "추가 질문"},
        )
        assert int_res.status_code == 200

        stop_res = client.post("/diagnostics/console/discussions/disc-01/stop")
        assert stop_res.status_code == 200
        assert stop_res.json()["stoppedByUser"] is True

        del_res = client.delete("/diagnostics/console/discussions/disc-01")
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True

        bad_path = client.get("/diagnostics/console/discussions/bad..id")
        assert bad_path.status_code == 400


def test_gateway_app_contains_zero_cli_subprocess_execution() -> None:
    """Enforce zero subprocess execution or os.killpg anywhere under heterarchy-gateway/app."""
    app_root = Path(__file__).resolve().parents[2] / "app"
    forbidden = ("create_subprocess_exec", "os.killpg", "subprocess.")
    for py_file in app_root.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for marker in forbidden:
            assert marker not in text, f"Forbidden subprocess call {marker!r} in {py_file}"

    cli_discovery_forbidden = ("shutil.which", "zsh", "bash", "/opt/homebrew")
    for rel_path in (
        "console/application/console_cli_app.py",
        "console/utils/cli_utils.py",
    ):
        cli_text = (app_root / rel_path).read_text(encoding="utf-8")
        for marker in cli_discovery_forbidden:
            assert marker not in cli_text, f"Forbidden CLI discovery {marker!r} in {rel_path}"


def test_backend_owns_untruncated_multi_round_discussion_context_budget() -> None:
    """Accept large discussion messages (>16k chars) and compact middle turns on backend only."""
    from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
    from app.console.utils.chat_context_utils import bound_cli_prompt_budget

    def discussion_prompt(*, filler_repeats: int) -> str:
        turns = [
            {"role": role, "text": opening + ("근거A " * filler_repeats)}
            for role, opening in (
                ("a", "첫 핵심 테제 "),
                ("b", "중간 반론 1 "),
                ("moderator", "중간 쟁점 정리 "),
                ("a", "최신 심화 응답 "),
            )
        ]
        payload = {
            "goal": "적응형 다중 라운드 토론 설계",
            "previousTurns": turns,
        }
        return "토론 하네스 지침\n\n" + json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        )

    within_budget = discussion_prompt(filler_repeats=1_200)
    assert len(within_budget) > 19_000
    validated = ConsoleChatRequest(
        thread_id="discussion-budget-1", message=within_budget, workspace_id=None
    )
    assert validated.message == within_budget
    assert bound_cli_prompt_budget(prompt=within_budget) == within_budget

    # Over the budget the goal, the opening turn and the latest turn survive.
    compacted = bound_cli_prompt_budget(prompt=discussion_prompt(filler_repeats=10_000))
    assert len(compacted) <= 120_000
    assert len(compacted.encode()) <= 220_000
    assert "적응형 다중 라운드 토론 설계" in compacted
    assert "첫 핵심 테제" in compacted
    assert "최신 심화 응답" in compacted
    assert "백엔드 문맥 예산으로 이전 중간 발언" in compacted
