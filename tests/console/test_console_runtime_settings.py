"""Contract tests for unified Console runtime domain, OAuth/MCP origin, and build-root settings."""

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.console.utils.runtime_settings_utils import sync_runtime_env_defaults
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.discussion_test_builder import write_executable
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_VALID_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")
_LOOPBACK_HEADERS = {"host": "127.0.0.1:7979"}


@dataclass(slots=True)
class _UpstreamSyncRecorder:
    """Capture Runner and Orchestration CLI configuration sync payloads across requests."""

    runner_puts: list[JsonObject] = field(default_factory=list)
    orchestration_puts: list[JsonObject] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Handle mock Runner and Orchestration HTTP calls."""
        decoded: JsonValue = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        body: JsonObject = decoded if isinstance(decoded, dict) else {}
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            self.runner_puts.append(body)
            return httpx.Response(status.HTTP_200_OK, json=body)
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"tools": [], "detected_at_ms": 1700000000000},
            )
        if request.method == "PUT" and request.url.path == "/internal/v1/cli-config":
            self.orchestration_puts.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "codexBinary": body.get("codexBinary", "codex"),
                    "agyBinary": body.get("agyBinary", "agy"),
                    "claudeBinary": body.get("claudeBinary", "claude"),
                    "jsonStream": True,
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/cli-config":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "codexBinary": "codex",
                    "agyBinary": "agy",
                    "claudeBinary": "claude",
                    "jsonStream": True,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})


def _build_runtime_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorder: _UpstreamSyncRecorder,
) -> TestClient:
    """Build an isolated Gateway TestClient with mock Runner/Orchestration and clean env."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.delenv("GATEWAY_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)
    return (
        GatewayTestClientBuilder()
        .with_local_state(
            tmp_path,
            monkeypatch=monkeypatch,
            media_dir=True,
            clear_fallback_dir=False,
        )
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(recorder.handle)
        .with_runner_config_handler(recorder.handle)
        .build_client()
    )


def test_runtime_settings_lifecycle_updates_oauth_mcp_origins_and_enforces_build_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify default loopback state, domain/build-root activation, upstream sync, and clearing."""
    recorder = _UpstreamSyncRecorder()
    allowed_agy = write_executable(directory=tmp_path / "allowed-bin", name="agy")
    allowed_claude = write_executable(directory=tmp_path / "allowed-bin", name="claude")
    forbidden_dir = tmp_path / "ExternalSSD" / "RustBuild"
    forbidden_codex = write_executable(directory=forbidden_dir / "bin", name="codex")

    with _build_runtime_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        recorder=recorder,
    ) as client:
        # 1) Default loopback state has no public domain and disables OAuth MCP on loopback HTTP.
        initial = client.get(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
        )
        assert initial.status_code == status.HTTP_200_OK
        assert initial.json() == {
            "public_domain": None,
            "effective_gateway_origin": "http://127.0.0.1:7979",
            "effective_mcp_origin": "http://127.0.0.1:7979",
            "mcp_domain_registered": False,
            "excluded_build_root": None,
            "effective_excluded_build_roots": [],
            "updated_at_ms": 0,
        }

        for loopback_host in ("127.0.0.1:7979", "localhost:7979", "[::1]:7979"):
            loopback_status = client.get(
                "/diagnostics/console/oauth-mcp-status",
                headers={"host": loopback_host},
            )
            assert loopback_status.status_code == status.HTTP_200_OK
            assert loopback_status.json()["oauth_enabled"] is False
            assert loopback_status.json()["mcp_endpoint_url"] == f"http://{loopback_host}/mcp"

        # Register allowed CLI overrides first to verify runtime-settings PUT preserves them.
        cli_reg = client.post(
            "/diagnostics/console/cli/path",
            headers=_LOOPBACK_HEADERS,
            json={"tool": "agy", "path": str(allowed_agy)},
        )
        assert cli_reg.status_code == status.HTTP_200_OK
        claude_reg = client.post(
            "/diagnostics/console/cli/path",
            headers=_LOOPBACK_HEADERS,
            json={"tool": "claude", "path": str(allowed_claude)},
        )
        assert claude_reg.status_code == status.HTTP_200_OK

        # 2) Configure bare public_domain + excluded_build_root with trailing slash.
        updated = client.put(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
            json={
                "public_domain": "MCP.Example.com/",
                "excluded_build_root": f"{forbidden_dir}/",
            },
        )
        assert updated.status_code == status.HTTP_200_OK
        updated_body = updated.json()
        expected_root = str(forbidden_dir)
        assert updated_body["public_domain"] == "https://mcp.example.com"
        assert updated_body["effective_gateway_origin"] == "http://127.0.0.1:7979"
        assert updated_body["effective_mcp_origin"] == "https://mcp.example.com"
        assert updated_body["mcp_domain_registered"] is True
        assert updated_body["excluded_build_root"] == expected_root
        assert updated_body["effective_excluded_build_roots"] == [expected_root]
        assert updated_body["updated_at_ms"] > 0

        assert recorder.runner_puts[-1] == {
            "codex_path": None,
            "agy_path": str(allowed_agy),
            "claude_path": str(allowed_claude),
            "excluded_build_root": expected_root,
            "mcp_servers": [],
        }
        assert recorder.orchestration_puts[-1] == {"excludedBuildRoot": expected_root}

        # Subsequent CLI read_settings preserves excluded_build_root and forwards claudeBinary.
        cli_read = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert cli_read.status_code == status.HTTP_200_OK
        assert recorder.runner_puts[-1]["excluded_build_root"] == expected_root
        assert recorder.runner_puts[-1]["claude_path"] == str(allowed_claude)
        assert recorder.orchestration_puts[-1]["excludedBuildRoot"] == expected_root
        assert recorder.orchestration_puts[-1]["claudeBinary"] == "claude"

        # Loopback oauth-mcp-status and all OAuth/MCP discovery routes advertise public_domain.
        active_oauth = client.get(
            "/diagnostics/console/oauth-mcp-status",
            headers=_LOOPBACK_HEADERS,
        ).json()
        assert active_oauth["oauth_enabled"] is True
        assert active_oauth["mcp_endpoint_url"] == "https://mcp.example.com/mcp"
        assert (
            active_oauth["protected_resource_url"]
            == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
        )
        assert (
            active_oauth["authorization_server_url"]
            == "https://mcp.example.com/.well-known/oauth-authorization-server"
        )

        for pr_path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            pr_body = client.get(pr_path, headers=_LOOPBACK_HEADERS).json()
            assert pr_body["resource"] == "https://mcp.example.com/mcp"
            assert pr_body["authorization_servers"] == ["https://mcp.example.com"]

        for as_path in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/openid-configuration",
        ):
            as_body = client.get(as_path, headers=_LOOPBACK_HEADERS).json()
            assert as_body["issuer"] == "https://mcp.example.com"
            assert as_body["authorization_endpoint"] == "https://mcp.example.com/oauth/authorize"
            assert as_body["token_endpoint"] == "https://mcp.example.com/oauth/token"  # noqa: S105
            assert as_body["registration_endpoint"] == "https://mcp.example.com/oauth/register"

        mcp_info = client.get("/mcp", headers=_LOOPBACK_HEADERS).json()
        assert (
            mcp_info["oauth_protected_resource"]
            == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
        )

        mcp_denied = client.post(
            "/mcp",
            headers={**_LOOPBACK_HEADERS, "authorization": "Bearer invalid-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert mcp_denied.status_code == status.HTTP_401_UNAUTHORIZED
        assert mcp_denied.headers["www-authenticate"] == (
            'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'
        )

        # CLI path, chat imagePaths, and media staging under excluded_build_root are rejected.
        cli_blocked = client.post(
            "/diagnostics/console/cli/path",
            headers=_LOOPBACK_HEADERS,
            json={"tool": "codex", "path": str(forbidden_codex)},
        )
        assert cli_blocked.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        chat_blocked = client.post(
            "/diagnostics/console/chat",
            headers=_LOOPBACK_HEADERS,
            json={
                "thread_id": "thread-build-root",
                "message": "Inspect",
                "imagePaths": [f"{expected_root}/leak.png"],
                "workspace_id": None,
            },
        )
        assert chat_blocked.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        sync_runtime_env_defaults(
            public_origin=None,
            excluded_build_root=None,
            rust_build_root=None,
            console_media_dir=Path(f"{expected_root}/media"),
        )
        media_blocked = client.post(
            "/diagnostics/console/media",
            headers=_LOOPBACK_HEADERS,
            json={
                "images": [
                    {
                        "name": "blocked.png",
                        "mediaType": "image/png",
                        "dataBase64": _VALID_PNG_B64,
                    }
                ]
            },
        )
        assert media_blocked.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        sync_runtime_env_defaults(
            public_origin=None,
            excluded_build_root=None,
            rust_build_root=None,
            console_media_dir=tmp_path / "media",
        )

        # 3) Clearing both settings restores None, disables loopback OAuth, and unblocks CLI path.
        cleared = client.put(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
            json={"public_domain": "", "excluded_build_root": ""},
        )
        assert cleared.status_code == status.HTTP_200_OK
        cleared_body = cleared.json()
        assert cleared_body["public_domain"] is None
        assert cleared_body["mcp_domain_registered"] is False
        assert cleared_body["effective_mcp_origin"] == "http://127.0.0.1:7979"
        assert cleared_body["excluded_build_root"] is None
        assert cleared_body["effective_excluded_build_roots"] == []
        assert cleared_body["updated_at_ms"] > updated_body["updated_at_ms"]

        assert recorder.runner_puts[-1] == {
            "codex_path": None,
            "agy_path": str(allowed_agy),
            "claude_path": str(allowed_claude),
            "excluded_build_root": None,
            "mcp_servers": [],
        }
        assert recorder.orchestration_puts[-1] == {"excludedBuildRoot": ""}

        restored_oauth = client.get(
            "/diagnostics/console/oauth-mcp-status",
            headers=_LOOPBACK_HEADERS,
        ).json()
        assert restored_oauth["oauth_enabled"] is False
        assert restored_oauth["mcp_endpoint_url"] == "http://127.0.0.1:7979/mcp"

        cli_unblocked = client.post(
            "/diagnostics/console/cli/path",
            headers=_LOOPBACK_HEADERS,
            json={"tool": "codex", "path": str(forbidden_codex)},
        )
        assert cli_unblocked.status_code == status.HTTP_200_OK


def test_runtime_settings_rejects_invalid_inputs_fail_closed_and_honors_env_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject insecure/loopback/credentialed domains, bad build roots, and remote peers."""
    recorder = _UpstreamSyncRecorder()
    unset: JsonObject = {"public_domain": None, "excluded_build_root": None}
    invalid_cases: dict[str, JsonObject] = {
        "http_scheme": {"public_domain": "http://insecure.example.com"},
        "loopback_host": {"public_domain": "https://localhost:7979"},
        "credentials": {"public_domain": "https://user:pass@example.com"},
        "non_root_path": {"public_domain": "https://mcp.example.com/subpath"},
        "query_string": {"public_domain": "https://mcp.example.com?mode=1"},
        "relative_build_root": {"excluded_build_root": "relative/path"},
        "root_slash_build_root": {"excluded_build_root": "/"},
        "parent_traversal_build_root": {"excluded_build_root": "/tmp/../etc"},  # noqa: S108
        "single_dot_build_root": {"excluded_build_root": "/tmp/./etc"},  # noqa: S108
        "trailing_space_build_root": {"excluded_build_root": "/srv/build /"},
    }

    with _build_runtime_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        recorder=recorder,
    ) as client:
        seed = client.put(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
            json={
                "public_domain": "mcp.seed.example.com:8443",
                "excluded_build_root": "/Volumes/ExternalSSD/RustBuild",
            },
        )
        assert seed.status_code == status.HTTP_200_OK
        seeded_snapshot = seed.json()
        assert seeded_snapshot["public_domain"] == "https://mcp.seed.example.com:8443"

        for case_name, bad_payload in invalid_cases.items():
            rejected = client.put(
                "/diagnostics/console/runtime-settings",
                headers=_LOOPBACK_HEADERS,
                json={**unset, **bad_payload},
            )
            assert rejected.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, case_name
            assert all(name in rejected.json()["detail"] for name in bad_payload), case_name

        # Persisted settings remain untouched after all rejected mutations.
        unchanged = client.get(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
        ).json()
        assert unchanged == seeded_snapshot

        # Forwarded/remote requests to runtime-settings are forbidden.
        forwarded_get = client.get(
            "/diagnostics/console/runtime-settings",
            headers={**_LOOPBACK_HEADERS, "x-forwarded-for": "203.0.113.10"},
        )
        assert forwarded_get.status_code == status.HTTP_403_FORBIDDEN
        forwarded_put = client.put(
            "/diagnostics/console/runtime-settings",
            headers={**_LOOPBACK_HEADERS, "x-forwarded-for": "203.0.113.10"},
            json={"public_domain": "", "excluded_build_root": ""},
        )
        assert forwarded_put.status_code == status.HTTP_403_FORBIDDEN

        # Clear DB domain and verify GATEWAY_PUBLIC_ORIGIN + HETERARCHY_EXCLUDED_BUILD_ROOT fallbacks.
        client.put(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
            json=unset,
        )
        sync_runtime_env_defaults(
            public_origin="https://env-mcp.example.com",
            excluded_build_root="/Volumes/EnvSSD/RustBuild",
            rust_build_root=None,
            console_media_dir=tmp_path / "media",
        )

        env_settings = client.get(
            "/diagnostics/console/runtime-settings",
            headers=_LOOPBACK_HEADERS,
        ).json()
        assert env_settings["public_domain"] is None
        assert env_settings["effective_mcp_origin"] == "https://env-mcp.example.com"
        assert env_settings["mcp_domain_registered"] is True
        assert env_settings["excluded_build_root"] is None
        assert env_settings["effective_excluded_build_roots"] == ["/Volumes/EnvSSD/RustBuild"]

        env_oauth = client.get(
            "/diagnostics/console/oauth-mcp-status",
            headers=_LOOPBACK_HEADERS,
        ).json()
        assert env_oauth["oauth_enabled"] is True
        assert env_oauth["mcp_endpoint_url"] == "https://env-mcp.example.com/mcp"


def test_cli_read_probe_reconciles_drift_once_without_redundant_puts_or_runner_flip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GET /diagnostics/console/cli avoids Runner PUT flip-flops and skips Orchestration PUT when synced."""
    orch_state: JsonObject = {
        "codexBinary": "codex",
        "agyBinary": "agy",
        "claudeBinary": "claude",
        "jsonStream": True,
    }
    runner_puts: list[JsonObject] = []
    orch_puts: list[JsonObject] = []
    settings_queries: list[dict[str, str]] = []
    put_status: int | None = status.HTTP_200_OK

    def handle(request: httpx.Request) -> httpx.Response:
        decoded: JsonValue = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        body: JsonObject = decoded if isinstance(decoded, dict) else {}
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            runner_puts.append(body)
            return httpx.Response(status.HTTP_200_OK, json=body)
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            settings_queries.append(dict(request.url.params))
            return httpx.Response(
                status.HTTP_200_OK,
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
                            "version": "1.0.0",
                            "login_state": "logged_in",
                            "login_detail": "ok",
                            "json_stream_mode": "codex exec --json",
                            "notes": [],
                        },
                    ],
                    "detected_at_ms": 1700000000000,
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/cli-config":
            return httpx.Response(status.HTTP_200_OK, json=dict(orch_state))
        if request.method == "PUT" and request.url.path == "/internal/v1/cli-config":
            orch_puts.append(body)
            if put_status is None:
                raise httpx.ConnectError("orchestration down", request=request)
            if put_status != status.HTTP_200_OK:
                return httpx.Response(put_status, json={"detail": "rejected"})
            orch_state.update(body)
            if orch_state["excludedBuildRoot"] == "":
                del orch_state["excludedBuildRoot"]  # The real GET omits an unset root.
            return httpx.Response(status.HTTP_200_OK, json=dict(orch_state))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(handle)
        .with_runner_config_handler(handle)
        .build_client()
    ) as client:
        assert orch_puts == [{"excludedBuildRoot": ""}]
        orch_puts.clear()

        # 1) Initial drift ("codex" -> "/opt/homebrew/bin/codex"): 0 Runner PUTs, 1 Orch PUT.
        first = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert first.status_code == status.HTTP_200_OK
        assert len(runner_puts) == 0
        assert len(orch_puts) == 1
        assert orch_puts[0]["codexBinary"] == "/opt/homebrew/bin/codex"
        assert settings_queries[-1] == {"codex_path": "", "agy_path": "", "claude_path": ""}

        # 2) Repeated read probe when Orchestration already matches: 0 Runner PUTs, 0 new Orch PUTs.
        second = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert second.status_code == status.HTTP_200_OK
        assert len(runner_puts) == 0
        assert len(orch_puts) == 1
        assert any(
            "Orchestration 동기화 완료" in note for note in second.json()["tools"][0]["notes"]
        )

        # 3) If Orchestration restarts and resets to defaults, next read probe self-heals with 1 PUT.
        orch_state["codexBinary"] = "codex"
        healed = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert healed.status_code == status.HTTP_200_OK
        assert len(runner_puts) == 0
        assert len(orch_puts) == 2
        assert orch_puts[-1]["codexBinary"] == "/opt/homebrew/bin/codex"

        # 4) A stale build root alone is drift: a rejected PUT is logged, the next read clears it.
        orch_state["excludedBuildRoot"] = "/stale/build"
        put_status = status.HTTP_422_UNPROCESSABLE_CONTENT
        rejected = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert "Orchestration 동기화: HTTP 422" in rejected.json()["tools"][0]["notes"]
        assert "Orchestration CLI config sync rejected: HTTP 422" in caplog.messages
        put_status = None
        client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert any(m.startswith("Orchestration CLI config sync failed: ") for m in caplog.messages)
        put_status = status.HTTP_200_OK
        for _ in range(2):
            client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
        assert len(orch_puts) == 5
        assert orch_puts[-1] == {
            "codexBinary": "/opt/homebrew/bin/codex",
            "agyBinary": "agy",
            "claudeBinary": "claude",
            "jsonStream": True,
            "excludedBuildRoot": "",
            "codexEnabled": True,
            "agyEnabled": True,
            "claudeEnabled": True,
        }
        assert "excludedBuildRoot" not in orch_state
