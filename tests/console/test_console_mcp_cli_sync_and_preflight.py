"""Contract tests for Claude/Gemini discovery, 3-CLI atomic sync, and auto-syncing preflight."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

import app.console.application.mcp_registry.console_mcp_https_probe as https_probe_mod
from app.console.application.mcp_registry.console_mcp_https_probe import (
    clear_https_mcp_probe_cache,
)
from app.console.utils.mcp_parser_utils import claude_desktop_config_path
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.discussion_test_builder import write_executable as _write_executable
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _write_json(*, path: Path, payload: JsonObject) -> None:
    """Create parent directories and write a UTF-8 JSON test fixture file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _register_project(*, client: TestClient, project_id: str, name: str, host_path: Path) -> str:
    """Register one local Console project and return its canonical workspace UUID."""
    host_path.mkdir(parents=True, exist_ok=True)
    resp = client.post(
        "/diagnostics/console/projects",
        json={"project_id": project_id, "display_name": name, "host_path": str(host_path)},
    )
    assert resp.status_code == status.HTTP_200_OK, resp.text
    for item in resp.json()["projects"]:
        if item["project_id"] == project_id:
            return str(item["workspace_id"])
    raise AssertionError(f"project {project_id} missing from projects response")


def _register_server(*, client: TestClient, payload: JsonObject) -> None:
    """Register one MCP catalog entry via PUT /diagnostics/console/mcp-registry/{server_id}."""
    server_id = payload["serverId"]
    assert isinstance(server_id, str)
    resp = client.put(f"/diagnostics/console/mcp-registry/{server_id}", json=payload)
    assert resp.status_code == status.HTTP_200_OK, resp.text


def _mcp_payload(
    *,
    server_id: str,
    url: str | None = None,
    command: str | None = None,
    args: list[str] | None = None,
    env_keys: list[str] | None = None,
    scope: str = "global",
    workspace_ids: list[str] | None = None,
    enabled: bool = True,
) -> JsonObject:
    """Build one strict streamable_http or stdio MCP registration payload."""
    is_http = url is not None
    args_wire: list[JsonValue] = list(args) if args is not None else []
    env_wire: list[JsonValue] = list(env_keys) if env_keys is not None else []
    ws_wire: list[JsonValue] = list(workspace_ids) if workspace_ids is not None else []
    base: JsonObject = {
        "serverId": server_id,
        "transport": "streamable_http" if is_http else "stdio",
        "accessClass": "read_only",
        "scope": scope,
        "workspaceIds": ws_wire,
        "enabled": enabled,
    }
    if is_http:
        base["url"] = url
    else:
        base["command"] = command
        base["args"] = args_wire
        base["envKeys"] = env_wire
    return base


def test_claude_and_gemini_cli_discovery_includes_global_and_project_scopes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Discover Claude Code global/project, Claude Desktop, and Gemini global/workspace MCPs."""
    fake_home = tmp_path / "home"
    proj_dir = tmp_path / "projects" / "alpha-app"
    proj_dir.mkdir(parents=True, exist_ok=True)
    runnable_bin = _write_executable(directory=fake_home / ".local" / "bin", name="alpha-mcp")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    claude_srv: JsonObject = {
        "type": "http",
        "url": "https://claude-global.example.test/mcp",
    }
    proj_srv: JsonObject = {
        "type": "stdio",
        "command": str(runnable_bin),
        "args": ["--serve"],
        "env": {"CLAUDE_SECRET_KEY": "top-secret-claude-value"},
    }
    _write_json(
        path=fake_home / ".claude.json",
        payload={
            "numStartups": 9,
            "mcpServers": {"claude-global-srv": claude_srv},
            "projects": {str(proj_dir): {"mcpServers": {"claude-proj-srv": proj_srv}}},
        },
    )
    _write_json(
        path=claude_desktop_config_path(),
        payload={"mcpServers": {"claude-desktop-srv": {"url": "https://desktop.example.test/mcp"}}},
    )
    _write_json(
        path=fake_home / ".gemini" / "settings.json",
        payload={
            "selectedAuthType": "oauth-personal",
            "mcpServers": {"gemini-global-srv": {"url": "https://gemini-global.example.test/mcp"}},
        },
    )
    _write_json(
        path=proj_dir / ".gemini" / "settings.json",
        payload={"mcpServers": {"gemini-ws-srv": {"command": str(runnable_bin), "args": ["--ws"]}}},
    )

    ws_id = "22222222-2222-4222-8222-222222222222"
    with GatewayTestClientBuilder().build_client() as client:
        canonical_ws = _register_project(
            client=client, project_id=ws_id, name="alpha-app", host_path=proj_dir
        )
        disc_resp = client.get("/diagnostics/console/mcp-registry?includeDiscovered=true")
        assert disc_resp.status_code == status.HTTP_200_OK, disc_resp.text
        assert "top-secret-claude-value" not in disc_resp.text

        by_id = {item["serverId"]: item for item in disc_resp.json()["discoveredCandidates"]}
        expected: dict[str, tuple[str, str, list[str]]] = {
            "claude-global-srv": ("claude_global", "global", []),
            "claude-desktop-srv": ("claude_global", "global", []),
            "claude-proj-srv": ("workspace_config", "workspace", [canonical_ws]),
            "gemini-global-srv": ("antigravity_global", "global", []),
            "gemini-ws-srv": ("workspace_config", "workspace", [canonical_ws]),
        }
        for sid, (src, scope, ws_ids) in expected.items():
            assert by_id[sid]["source"] == src
            assert by_id[sid]["suggestedScope"] == scope
            assert by_id[sid]["suggestedWorkspaceIds"] == ws_ids
        assert by_id["claude-proj-srv"]["envKeys"] == ["CLAUDE_SECRET_KEY"]


def test_cli_status_and_three_cli_sync_preserve_keys_and_reject_invalid_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync global/workspace MCP servers across Codex, Claude, Gemini while preserving config."""
    fake_home = tmp_path / "home"
    proj_ws = tmp_path / "projects" / "quant-lab"
    proj_ws.mkdir(parents=True, exist_ok=True)
    ws_bin = _write_executable(directory=tmp_path / "bin", name="ws-tool-bin")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        '# Keep operator top-level comment\nmodel = "gpt-5.4"\n\n'
        '[mcp_servers.other-codex]\nurl = "https://other-codex.example.test/mcp"\n\n'
        '[mcp_servers.alpha]\nurl = "https://stale.example.test/mcp"\nenabled = false\n'
        'bearer_token_env_var = "ALPHA_BEARER"\nenv_vars = ["ALPHA_ENV_VAR"]\n\n'
        '[mcp_servers.alpha.http_headers]\nX-Codex-Header = "keep-codex-hdr"\n\n'
        '[mcp_servers.alpha.env]\nALPHA_SECRET = "keep-codex-env"\n',
        encoding="utf-8",
    )
    claude_cfg = fake_home / ".claude.json"
    _write_json(
        path=claude_cfg,
        payload={
            "numStartups": 42,
            "theme": "dark",
            "mcpServers": {
                "alpha": {
                    "type": "http",
                    "url": "https://stale.example.test/mcp",
                    "headers": {"X-Claude-Auth": "keep-claude-hdr"},
                },
                "other-claude": {"type": "http", "url": "https://other-claude.example.test/mcp"},
            },
            "projects": {
                str(proj_ws): {
                    "allowedTools": ["Read"],
                    "mcpServers": {
                        "keep-proj": {"type": "http", "url": "https://keep-proj.example.test/mcp"}
                    },
                }
            },
        },
    )
    agy_cfg = fake_home / ".gemini" / "antigravity" / "mcp_config.json"
    _write_json(
        path=agy_cfg,
        payload={
            "customRootKey": "keep-agy-root",
            "mcpServers": {
                "alpha": {
                    "url": "https://stale.example.test/mcp",
                    "disabled": True,
                    "headers": {"X-Agy": "keep-agy-hdr"},
                    "env": {"AGY_KEEP": "keep-agy-env"},
                }
            },
        },
    )
    gemini_settings = fake_home / ".gemini" / "settings.json"
    _write_json(
        path=gemini_settings,
        payload={
            "selectedAuthType": "oauth-personal",
            "mcpServers": {"other-gem": {"url": "https://other-gem.example.test/mcp"}},
        },
    )

    ws_id = "33333333-3333-4333-8333-333333333333"
    with GatewayTestClientBuilder().build_client() as client:
        canonical_ws = _register_project(
            client=client, project_id=ws_id, name="quant-lab", host_path=proj_ws
        )
        _register_server(
            client=client,
            payload=_mcp_payload(server_id="alpha", url="https://alpha.example.test/mcp"),
        )
        _register_server(
            client=client,
            payload=_mcp_payload(
                server_id="ws-tool",
                command=str(ws_bin),
                args=["--mode", "fast"],
                env_keys=["WS_API_KEY"],
                scope="workspace",
                workspace_ids=[canonical_ws],
            ),
        )

        initial = client.get(
            "/diagnostics/console/mcp-registry/cli-status", params={"workspaceId": canonical_ws}
        )
        assert initial.status_code == status.HTTP_200_OK, initial.text
        assert initial.json()["cliConfigPaths"] == {
            "codex": str(codex_cfg),
            "claude": str(claude_cfg),
            "gemini": str(agy_cfg),
        }
        init_map = {item["serverId"]: item for item in initial.json()["servers"]}
        assert (
            init_map["alpha"]["codex"],
            init_map["alpha"]["claude"],
            init_map["alpha"]["gemini"],
        ) == (
            False,
            True,
            False,
        )
        assert (
            init_map["ws-tool"]["codex"],
            init_map["ws-tool"]["claude"],
            init_map["ws-tool"]["gemini"],
        ) == (
            False,
            False,
            False,
        )

        sync_alpha = client.post(
            "/diagnostics/console/mcp-registry/alpha/cli-sync",
            json={
                "connectClis": ["codex", "codex", "claude", "gemini"],
                "workspaceId": canonical_ws,
            },
        )
        assert sync_alpha.status_code == status.HTTP_200_OK, sync_alpha.text
        alpha_row = {item["serverId"]: item for item in sync_alpha.json()["servers"]}["alpha"]
        assert alpha_row == {"serverId": "alpha", "codex": True, "claude": True, "gemini": True}

        codex_text = codex_cfg.read_text(encoding="utf-8")
        assert "# Keep operator top-level comment" in codex_text
        codex_doc = tomllib.loads(codex_text)
        assert codex_doc["model"] == "gpt-5.4" and "other-codex" in codex_doc["mcp_servers"]
        assert codex_doc["mcp_servers"]["alpha"] == {
            "url": "https://alpha.example.test/mcp",
            "bearer_token_env_var": "ALPHA_BEARER",
            "env_vars": ["ALPHA_ENV_VAR"],
            "http_headers": {"X-Codex-Header": "keep-codex-hdr"},
            "env": {"ALPHA_SECRET": "keep-codex-env"},
        }
        claude_doc = json.loads(claude_cfg.read_text(encoding="utf-8"))
        assert claude_doc["numStartups"] == 42 and claude_doc["theme"] == "dark"
        assert claude_doc["mcpServers"]["alpha"] == {
            "type": "http",
            "url": "https://alpha.example.test/mcp",
            "headers": {"X-Claude-Auth": "keep-claude-hdr"},
        }
        agy_doc = json.loads(agy_cfg.read_text(encoding="utf-8"))
        assert agy_doc["customRootKey"] == "keep-agy-root"
        assert agy_doc["mcpServers"]["alpha"] == {
            "url": "https://alpha.example.test/mcp",
            "env": {"AGY_KEEP": "keep-agy-env"},
            "headers": {"X-Agy": "keep-agy-hdr"},
        }
        gem_doc = json.loads(gemini_settings.read_text(encoding="utf-8"))
        assert gem_doc["selectedAuthType"] == "oauth-personal"
        assert gem_doc["mcpServers"]["alpha"] == {"url": "https://alpha.example.test/mcp"}

        sync_ws = client.post(
            "/diagnostics/console/mcp-registry/ws-tool/cli-sync",
            json={"connectClis": ["codex", "claude", "gemini"], "workspaceId": canonical_ws},
        )
        assert sync_ws.status_code == status.HTTP_200_OK, sync_ws.text
        assert tomllib.loads(codex_cfg.read_text(encoding="utf-8"))["mcp_servers"]["ws-tool"] == {
            "command": str(ws_bin),
            "args": ["--mode", "fast"],
            "env_vars": ["WS_API_KEY"],
        }
        claude_ws = json.loads(claude_cfg.read_text(encoding="utf-8"))
        assert "ws-tool" not in claude_ws["mcpServers"]
        proj_entry = claude_ws["projects"][str(proj_ws)]
        assert proj_entry["allowedTools"] == ["Read"] and "keep-proj" in proj_entry["mcpServers"]
        assert proj_entry["mcpServers"]["ws-tool"] == {
            "type": "stdio",
            "command": str(ws_bin),
            "args": ["--mode", "fast"],
        }

        for sid in ("alpha", "ws-tool"):
            disc = client.post(
                f"/diagnostics/console/mcp-registry/{sid}/cli-sync",
                json={"disconnectClis": ["codex", "claude", "gemini"], "workspaceId": canonical_ws},
            )
            assert disc.status_code == status.HTTP_200_OK, disc.text
            row = {item["serverId"]: item for item in disc.json()["servers"]}[sid]
            assert row == {"serverId": sid, "codex": False, "claude": False, "gemini": False}

        assert set(tomllib.loads(codex_cfg.read_text(encoding="utf-8"))["mcp_servers"]) == {
            "other-codex"
        }
        final_claude = json.loads(claude_cfg.read_text(encoding="utf-8"))
        assert set(final_claude["mcpServers"]) == {"other-claude"}
        assert set(final_claude["projects"][str(proj_ws)]["mcpServers"]) == {"keep-proj"}
        assert set(json.loads(gemini_settings.read_text(encoding="utf-8"))["mcpServers"]) == {
            "other-gem"
        }

        overlap = client.post(
            "/diagnostics/console/mcp-registry/alpha/cli-sync",
            json={"connectClis": ["codex"], "disconnectClis": ["codex"]},
        )
        assert overlap.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        missing = client.post(
            "/diagnostics/console/mcp-registry/unknown-server/cli-sync",
            json={"connectClis": ["codex"]},
        )
        assert missing.status_code == status.HTTP_404_NOT_FOUND
        assert missing.json()["code"] == "MCP_SERVER_NOT_FOUND"


def test_preflight_auto_syncs_runner_returns_tool_names_and_keeps_probe_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconcile Runner first, expose toolNames & failure details, and keep /probe untouched."""
    clear_https_mcp_probe_cache()
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)

    healthy_bin = _write_executable(directory=tmp_path / "bin", name="healthy-stdio")
    zero_bin = _write_executable(directory=tmp_path / "bin", name="zero-tool-stdio")
    active_ws = "55555555-5555-4555-8555-555555555555"
    other_ws = "66666666-6666-4666-8666-666666666666"
    call_log: list[str] = []

    runner_routes: dict[str, JsonObject] = {
        "/v1/mcp/servers/healthy-stdio/probe": {
            "server_id": "healthy-stdio",
            "transport": "stdio",
            "access_class": "read_only",
            "healthy": True,
            "initialized": True,
            "tools_count": 2,
            "tool_names": ["read_note", "search_notes"],
            "tool_schemas": [],
        },
        "/v1/mcp/servers/zero-tool-stdio/probe": {
            "server_id": "zero-tool-stdio",
            "transport": "stdio",
            "access_class": "read_only",
            "healthy": True,
            "initialized": True,
            "tools_count": 0,
            "tool_names": [],
            "detail": "Upstream returned 0 tools with Bearer secret-token-xyz",
        },
        "/v1/mcp/servers/healthy-stdio/diagnostic-probe": {
            "serverId": "healthy-stdio",
            "status": "ready",
            "toolsCount": 2,
        },
    }

    def runner_handler(request: httpx.Request) -> httpx.Response:
        call_log.append(f"{request.method} {request.url.path}")
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            raw: JsonValue = json.loads(request.content.decode("utf-8"))
            assert isinstance(raw, dict)
            return httpx.Response(status.HTTP_200_OK, json=raw)
        if request.method == "POST" and request.url.path in runner_routes:
            return httpx.Response(status.HTTP_200_OK, json=runner_routes[request.url.path])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    def https_handler(request: httpx.Request) -> httpx.Response:
        if "down.mcp.test" in str(request.url):
            return httpx.Response(status.HTTP_502_BAD_GATEWAY, text="Bad Gateway")
        body = json.loads(request.content.decode("utf-8"))
        if body.get("method") == "initialize":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
            )
        return httpx.Response(
            status.HTTP_200_OK,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"tools": [{"name": "z_tool"}, {"name": "a_tool"}]},
            },
        )

    def mock_https_client(*, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
        active = transport if transport is not None else httpx.MockTransport(https_handler)
        return httpx.AsyncClient(timeout=2.5, follow_redirects=False, transport=active)

    monkeypatch.setattr(https_probe_mod, "_build_https_probe_client", mock_https_client)

    with (
        GatewayTestClientBuilder()
        .with_handler(runner_handler)
        .with_runner_config_handler(runner_handler)
        .build_client() as client
    ):
        specs = (
            _mcp_payload(server_id="healthy-stdio", command=str(healthy_bin)),
            _mcp_payload(server_id="zero-tool-stdio", command=str(zero_bin)),
            _mcp_payload(server_id="https-ok", url="https://ok.mcp.test/mcp"),
            _mcp_payload(server_id="https-502", url="https://down.mcp.test/mcp"),
            _mcp_payload(server_id="heterarchy", url="http://127.0.0.1:7979/mcp"),
            _mcp_payload(server_id="disabled-srv", url="https://dis.mcp.test/mcp", enabled=False),
            _mcp_payload(
                server_id="ws-other-srv",
                url="https://ws-other.mcp.test/mcp",
                scope="workspace",
                workspace_ids=[other_ws],
            ),
            _mcp_payload(server_id="bad-stdio", command="/nonexistent/missing-mcp-bin"),
        )
        for spec in specs:
            _register_server(client=client, payload=spec)

        call_log.clear()
        server_ids = [str(spec["serverId"]) for spec in specs]
        preflight = client.post(
            "/diagnostics/console/mcp-registry/preflight",
            json={"workspaceId": active_ws, "serverIds": server_ids},
        )
        assert preflight.status_code == status.HTTP_200_OK, preflight.text
        preflight_body = preflight.json()
        assert preflight_body["runnerSyncStatus"] == "applied"
        assert call_log[0] == "PUT /v1/cli/config"
        assert set(call_log[1:]) == {
            "POST /v1/mcp/servers/healthy-stdio/probe",
            "POST /v1/mcp/servers/zero-tool-stdio/probe",
        }

        by_id = {item["serverId"]: item for item in preflight_body["items"]}
        expected_items: dict[str, tuple[str, int | None, list[str], str | None]] = {
            "healthy-stdio": ("ready", 2, ["read_note", "search_notes"], None),
            "https-ok": ("ready", 2, ["a_tool", "z_tool"], None),
            "https-502": ("unavailable", None, [], "원격 MCP 서버 연결 불가 (HTTP 502)"),
            "heterarchy": ("unverified", None, [], "Heterarchy 제어 평면 MCP (호스트 CLI 전용)"),
            "disabled-srv": ("disabled", None, [], None),
            "ws-other-srv": ("not_synced", None, [], "현재 폴더 적용 범위 밖입니다."),
            "bad-stdio": (
                "unavailable",
                None,
                [],
                "실행 파일을 찾을 수 없거나 허용되지 않은 경로입니다.",
            ),
        }
        for sid, (exp_status, exp_count, exp_names, exp_detail) in expected_items.items():
            assert by_id[sid] == {
                "serverId": sid,
                "status": exp_status,
                "toolsCount": exp_count,
                "toolNames": exp_names,
                "detail": exp_detail,
            }
        assert by_id["zero-tool-stdio"]["status"] == "unavailable"
        assert by_id["zero-tool-stdio"]["toolsCount"] is None
        assert by_id["zero-tool-stdio"]["toolNames"] == []
        assert "Bearer [REDACTED]" in str(by_id["zero-tool-stdio"]["detail"])
        assert "secret-token-xyz" not in str(by_id["zero-tool-stdio"]["detail"])

        legacy_probe = client.post("/diagnostics/console/mcp-registry/healthy-stdio/probe", json={})
        assert legacy_probe.status_code == status.HTTP_200_OK, legacy_probe.text
        assert set(legacy_probe.json()) == {"serverId", "status", "toolsCount"}
        assert legacy_probe.json() == {
            "serverId": "healthy-stdio",
            "status": "ready",
            "toolsCount": 2,
        }
    clear_https_mcp_probe_cache()
