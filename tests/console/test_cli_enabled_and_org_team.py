"""Contract tests for per-CLI enable/disable, BFF blocking, and Organization teamId grafting."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.console.application.dag_run.console_dag_run_context_app import expected_forge_locator
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.shared.types.base_types import JsonObject, JsonValue
from tests.console.test_console_model_catalog import _canonical_catalog_payload
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_RUN_ID = "00000000-0000-0000-0000-000000000002"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_TEAM_ID = "00000000-0000-0000-0000-000000000077"
_ORGANIZATION_ID = "00000000-0000-0000-0000-000000000078"
_LOOPBACK_HEADERS = {"host": "127.0.0.1:7979"}


def _forge_scope_dict() -> JsonObject:
    """Build a revision-pinned ForgeWorkspaceScope payload."""
    result: JsonObject = {
        "workspace_id": _WORKSPACE_ID,
        "workspace_revision": 2,
        "locator": {
            "location_id": _LOCATION_ID,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    return result


def _cli_tool_entry(*, tool: str) -> JsonObject:
    """Build one Runner CLI status record omitting Gateway-managed enabled flag."""
    result: JsonObject = {
        "tool": tool,
        "display_name": tool,
        "configured_path": None,
        "effective_path": f"/usr/local/bin/{tool}",
        "source": "path",
        "detected_candidates": [f"/usr/local/bin/{tool}"],
        "executable_valid": True,
        "version": "1.0.0",
        "login_state": "logged_in",
        "login_detail": "ok",
        "json_stream_mode": "stream-json",
        "notes": [],
    }
    return result


@dataclass
class _IntegratedMockBackend:
    """Stateful mock transport for Forge, Orchestration, and Runner."""

    runner_available: bool = True
    return_team_id_on_run: bool = True
    orch_cli_state: JsonObject = field(
        default_factory=lambda: {
            "codexBinary": "/usr/local/bin/codex",
            "agyBinary": "/usr/local/bin/agy",
            "claudeBinary": "/usr/local/bin/claude",
            "jsonStream": True,
            "codexEnabled": True,
            "agyEnabled": True,
            "claudeEnabled": True,
        }
    )
    orch_cli_puts: list[JsonObject] = field(default_factory=list)
    runner_run_calls: list[str] = field(default_factory=list)
    discussion_calls: list[str] = field(default_factory=list)
    launch_bodies: list[JsonObject] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Handle Forge, Orchestration, and Runner requests deterministically."""
        now_ms = now_epoch_ms()
        path = request.url.path
        decoded: JsonValue = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        body: JsonObject = decoded if isinstance(decoded, dict) else {}

        if request.method == "PUT" and path == "/v1/cli/config":
            if not self.runner_available:
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"error": "down"})
            return httpx.Response(status.HTTP_200_OK, json=body)

        if request.method == "GET" and path == "/v1/cli/settings":
            if not self.runner_available:
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"error": "down"})
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "tools": [
                        _cli_tool_entry(tool="codex"),
                        _cli_tool_entry(tool="agy"),
                        _cli_tool_entry(tool="claude"),
                    ],
                    "detected_at_ms": now_ms,
                },
            )

        if path in ("/v1/runs", "/v1/runs/stream"):
            self.runner_run_calls.append(path)
            return httpx.Response(status.HTTP_200_OK, json={"run_id": "unexpected"})

        if request.method == "GET" and path == "/internal/v1/cli-config":
            return httpx.Response(status.HTTP_200_OK, json=dict(self.orch_cli_state))

        if request.method == "PUT" and path == "/internal/v1/cli-config":
            self.orch_cli_puts.append(body)
            self.orch_cli_state.update(body)
            return httpx.Response(status.HTTP_200_OK, json=dict(self.orch_cli_state))

        if request.method == "GET" and path == "/v1/model-catalog":
            return httpx.Response(status.HTTP_200_OK, json=_canonical_catalog_payload())

        if path.startswith("/v1/discussions"):
            self.discussion_calls.append(f"{request.method} {path}")
            return httpx.Response(status.HTTP_200_OK, json={})

        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            op = str(body["op"])
            req_id = str(body["request_id"])
            scope = ForgeWorkspaceScope.model_validate(_forge_scope_dict())
            locator = expected_forge_locator(scope=scope)
            if op == "location.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "location_id": _LOCATION_ID,
                                    "display_name": "local",
                                    "state": "enabled",
                                    "revision": 1,
                                }
                            ]
                        },
                    },
                )
            if op == "workspace.inventory":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "location_id": _LOCATION_ID,
                            "location_revision": 1,
                            "entries": [
                                {
                                    "status": "registered",
                                    "locator": locator,
                                    "display_name": "repo",
                                    "workspace": {
                                        "workspace_id": _WORKSPACE_ID,
                                        "workspace_revision": 2,
                                        "location_id": _LOCATION_ID,
                                        "root_path_base64": "L3RtcC9yZXBv",
                                        "root_fingerprint": "b" * 32,
                                        "created_at_ms": now_ms - 10_000,
                                        "updated_at_ms": now_ms,
                                    },
                                }
                            ],
                        },
                    },
                )
            if op == "activity.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "scope": {
                                "workspace_id": _WORKSPACE_ID,
                                "workspace_revision": 2,
                                "locator": locator,
                            },
                            "activities": [],
                        },
                    },
                )

        if request.method == "GET" and path == f"/internal/v1/workspaces/{_WORKSPACE_ID}/scopes":
            scope = ForgeWorkspaceScope.model_validate(_forge_scope_dict())
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _WORKSPACE_ID,
                    "scope": {
                        "workspaceId": _WORKSPACE_ID,
                        "locationId": _LOCATION_ID,
                        "locationRevision": 1,
                        "workspaceRevision": 2,
                        "locator": expected_forge_locator(scope=scope),
                        "active": True,
                        "revision": 3,
                        "generation": 1,
                        "updatedAtMs": now_ms,
                        "replayed": False,
                    },
                },
            )

        if request.method == "POST" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/launch":
            self.launch_bodies.append(body)
            raw_run = run_payload(
                workspace_id=_WORKSPACE_ID,
                dag_run_id=_RUN_ID,
                replayed=False,
                state="ACTIVE",
                execution_plan="GRAPH",
                staffing_policy="AUTO",
            )
            assert isinstance(raw_run, dict)
            launched_run: JsonObject = dict(raw_run)
            if self.return_team_id_on_run and "teamId" in body:
                launched_run["teamId"] = body["teamId"]
            if self.return_team_id_on_run and "organizationId" in body:
                launched_run["organizationId"] = body["organizationId"]
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": launched_run,
                    "members": [
                        member_payload(
                            dag_run_id=_RUN_ID,
                            workspace_id=_WORKSPACE_ID,
                            roster_name="coordinator",
                        )
                    ],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )

        if request.method == "GET" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}":
            raw_inspected = run_payload(
                workspace_id=_WORKSPACE_ID,
                dag_run_id=_RUN_ID,
                replayed=False,
                state="ACTIVE",
                execution_plan="GRAPH",
                staffing_policy="AUTO",
            )
            assert isinstance(raw_inspected, dict)
            inspected_run: JsonObject = dict(raw_inspected)
            if self.return_team_id_on_run:
                inspected_run["teamId"] = _TEAM_ID
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": inspected_run,
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                },
            )

        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: _IntegratedMockBackend,
    database_url: str | None,
) -> TestClient:
    """Build an isolated TestClient with local operator token and mock backend."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    (state_dir / "forge-api.token").write_text("Bearer test-forge-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    builder = (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(backend.handle)
        .with_runner_config_handler(backend.handle)
    )
    if database_url is not None:
        builder = builder.with_database_url(database_url)
    return builder.build_client()


def test_cli_enabled_persistence_fail_closed_last_tool_and_startup_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify POST /diagnostics/console/cli/enabled persistence, 400 guards, degraded read, and startup sync."""
    backend = _IntegratedMockBackend()
    with IsolatedPostgresSchema() as pg_schema:
        with _build_client(
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
            backend=backend,
            database_url=pg_schema.database_url,
        ) as client:
            # 1) Unknown tool rejected with 400.
            unknown = client.post(
                "/diagnostics/console/cli/enabled",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "gemini", "enabled": False},
            )
            assert unknown.status_code == status.HTTP_400_BAD_REQUEST

            # 2) Disabling codex persists, returns enabled=False, and syncs Orchestration.
            disabled_codex = client.post(
                "/diagnostics/console/cli/enabled",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "codex", "enabled": False},
            )
            assert disabled_codex.status_code == status.HTTP_200_OK
            flags = {entry["tool"]: entry["enabled"] for entry in disabled_codex.json()["tools"]}
            assert flags == {"codex": False, "agy": True, "claude": True}
            assert backend.orch_cli_puts[-1]["codexEnabled"] is False
            assert backend.orch_cli_puts[-1]["agyEnabled"] is True
            assert backend.orch_cli_puts[-1]["claudeEnabled"] is True

            # 3) Disabling second tool succeeds, but disabling last remaining tool fails closed (400).
            disabled_agy = client.post(
                "/diagnostics/console/cli/enabled",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "agy", "enabled": False},
            )
            assert disabled_agy.status_code == status.HTTP_200_OK
            last_tool = client.post(
                "/diagnostics/console/cli/enabled",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "claude", "enabled": False},
            )
            assert last_tool.status_code == status.HTTP_400_BAD_REQUEST

            # 4) Degraded Runner fallback preserves persisted enabled flags accurately.
            backend.runner_available = False
            degraded = client.get("/diagnostics/console/cli", headers=_LOOPBACK_HEADERS)
            assert degraded.status_code == status.HTTP_200_OK
            degraded_flags = {entry["tool"]: entry["enabled"] for entry in degraded.json()["tools"]}
            assert degraded_flags == {"codex": False, "agy": False, "claude": True}

        # 5) Gateway restart clears the unset build root and pushes stored disabled flags.
        backend.runner_available = True
        prior_puts = len(backend.orch_cli_puts)
        with _build_client(
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
            backend=backend,
            database_url=pg_schema.database_url,
        ) as restarted_client:
            assert backend.orch_cli_puts[prior_puts:] == [
                {"excludedBuildRoot": ""},
                {"codexEnabled": False, "agyEnabled": False, "claudeEnabled": True},
            ]
            re_enabled = restarted_client.post(
                "/diagnostics/console/cli/enabled",
                headers=_LOOPBACK_HEADERS,
                json={"tool": "agy", "enabled": True},
            )
            assert re_enabled.status_code == status.HTTP_200_OK
            assert {entry["tool"]: entry["enabled"] for entry in re_enabled.json()["tools"]} == {
                "codex": False,
                "agy": True,
                "claude": True,
            }
            saved_root = restarted_client.put(
                "/diagnostics/console/runtime-settings",
                headers=_LOOPBACK_HEADERS,
                json={"public_domain": None, "excluded_build_root": "/Volumes/ExternalSSD/Build"},
            )
            assert saved_root.status_code == status.HTTP_200_OK

        # 6) Once an excluded build root is stored, restart pushes the stored value.
        prior_puts = len(backend.orch_cli_puts)
        with _build_client(
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
            backend=backend,
            database_url=pg_schema.database_url,
        ):
            assert backend.orch_cli_puts[prior_puts:] == [
                {"excludedBuildRoot": "/Volumes/ExternalSSD/Build"},
                {"codexEnabled": False, "agyEnabled": True, "claudeEnabled": True},
            ]


def test_disabled_cli_blocks_chat_discussion_and_dag_launch_and_unions_excluded_models(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 422 CLI_PROVIDER_DISABLED across Chat, Discussion, and DAG Launch plus auto-exclusion."""
    backend = _IntegratedMockBackend()
    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        backend=backend,
        database_url=None,
    ) as client:
        toggle = client.post(
            "/diagnostics/console/cli/enabled",
            headers=_LOOPBACK_HEADERS,
            json={"tool": "codex", "enabled": False},
        )
        assert toggle.status_code == status.HTTP_200_OK

        # 1) Direct CLI chat (/chat) rejects disabled codex with 422 CLI_PROVIDER_DISABLED.
        chat_res = client.post(
            "/diagnostics/console/chat",
            headers=_LOOPBACK_HEADERS,
            json={
                "thread_id": "thread-disabled-codex",
                "provider": "codex",
                "model_id": "gpt-6.2-astra",
                "effect": "high",
                "message": "hello",
                "workspace_id": None,
            },
        )
        assert chat_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert chat_res.json()["code"] == "CLI_PROVIDER_DISABLED"

        # 2) Streaming CLI chat (/chat/stream) rejects disabled codex before opening SSE.
        stream_res = client.post(
            "/diagnostics/console/chat/stream",
            headers=_LOOPBACK_HEADERS,
            json={
                "thread_id": "thread-disabled-stream",
                "provider": "codex",
                "model_id": "gpt-6.2-astra",
                "effect": "high",
                "message": "hello",
                "workspace_id": None,
            },
        )
        assert stream_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert stream_res.json()["code"] == "CLI_PROVIDER_DISABLED"
        assert backend.runner_run_calls == []

        # 3) Discussion create rejects any seat targeting disabled codex.
        discussion_create = client.post(
            "/diagnostics/console/discussions",
            headers=_LOOPBACK_HEADERS,
            json={
                "goal": "Compare architectures",
                "models": {
                    "a": {
                        "id": "gpt-6.2-astra",
                        "provider": "codex",
                        "modelId": "gpt-6.2-astra",
                        "effect": "high",
                        "label": None,
                        "assistant": None,
                    },
                    "moderator": {
                        "id": "claude-opus-4-7",
                        "provider": "claude",
                        "modelId": "claude-opus-4-7",
                        "effect": "high",
                        "label": None,
                        "assistant": None,
                    },
                    "b": {
                        "id": "gemini-4-neon",
                        "provider": "agy",
                        "modelId": "gemini-4-neon",
                        "effect": "high",
                        "label": None,
                        "assistant": None,
                    },
                },
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert discussion_create.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert discussion_create.json()["code"] == "CLI_PROVIDER_DISABLED"

        # 4) Discussion resume/swap rejects swapping onto disabled codex.
        discussion_resume = client.post(
            "/diagnostics/console/discussions/disc-1/resume",
            headers=_LOOPBACK_HEADERS,
            json={
                "participantModelSwaps": [
                    {
                        "participantId": "seat-a",
                        "provider": "codex",
                        "modelId": "gpt-6.2-sol",
                        "reason": "Seat recovery",
                        "effect": "xhigh",
                    }
                ],
                "models": None,
            },
        )
        assert discussion_resume.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert discussion_resume.json()["code"] == "CLI_PROVIDER_DISABLED"
        assert backend.discussion_calls == []

        # 5) DAG-run launch rejects explicit codex coordinator with 422 CLI_PROVIDER_DISABLED.
        launch_endpoint = f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/launch"
        blocked_launch = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Run task",
                "scope": _forge_scope_dict(),
                "count": 2,
                "provider": "codex",
                "modelId": "gpt-6.2-astra",
                "effect": "high",
            },
        )
        assert blocked_launch.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert blocked_launch.json()["code"] == "CLI_PROVIDER_DISABLED"
        assert backend.launch_bodies == []

        # 6) DAG-run launch with enabled claude coordinator auto-unions all codex catalog models into excludedModels.
        allowed_launch = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Run task with claude",
                "scope": _forge_scope_dict(),
                "count": 2,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
                "excludedModelIds": ["custom-excluded"],
            },
        )
        assert allowed_launch.status_code == status.HTTP_201_CREATED, allowed_launch.text
        assert len(backend.launch_bodies) == 1
        forwarded_excluded = backend.launch_bodies[0]["excludedModels"]
        assert isinstance(forwarded_excluded, list)
        assert forwarded_excluded[0] == "custom-excluded"
        catalog_models = _canonical_catalog_payload()["models"]
        assert isinstance(catalog_models, list)
        expected_codex_ids = {
            model["id"]
            for model in catalog_models
            if isinstance(model, dict) and model["provider"] == "codex"
        }
        assert expected_codex_ids.issubset(set(forwarded_excluded))


def test_console_dag_run_launch_forwards_and_reads_back_team_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Organization teamId forwarding, DagRunSchema readback, omission default, and nil rejection."""
    backend = _IntegratedMockBackend()
    launch_endpoint = f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/launch"
    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        backend=backend,
        database_url=None,
    ) as client:
        # 1) Launching with teamId forwards teamId to Orchestration and reads back run.teamId.
        with_team = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Execute with team",
                "scope": _forge_scope_dict(),
                "count": 3,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
                "teamId": _TEAM_ID,
            },
        )
        assert with_team.status_code == status.HTTP_201_CREATED, with_team.text
        assert backend.launch_bodies[-1]["teamId"] == _TEAM_ID
        assert "organizationId" not in backend.launch_bodies[-1]
        assert with_team.json()["run"]["teamId"] == _TEAM_ID
        assert with_team.json()["run"]["organizationId"] is None

        # 1b) A native Organization Team forwards organizationId beside teamId and reads it back.
        with_organization = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Execute with native organization team",
                "scope": _forge_scope_dict(),
                "count": 3,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
                "teamId": _TEAM_ID,
                "organizationId": _ORGANIZATION_ID,
            },
        )
        assert with_organization.status_code == status.HTTP_201_CREATED, with_organization.text
        assert backend.launch_bodies[-1]["teamId"] == _TEAM_ID
        assert backend.launch_bodies[-1]["organizationId"] == _ORGANIZATION_ID
        assert with_organization.json()["run"]["organizationId"] == _ORGANIZATION_ID

        # 1c) organizationId without teamId is rejected at the BFF edge before any launch.
        forwarded_launches = len(backend.launch_bodies)
        organization_only = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Organization without team",
                "scope": _forge_scope_dict(),
                "count": 2,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
                "organizationId": _ORGANIZATION_ID,
            },
        )
        assert organization_only.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert len(backend.launch_bodies) == forwarded_launches

        # 2) Launching without teamId omits teamId upstream and validates run.teamId as None.
        without_team = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Execute without team",
                "scope": _forge_scope_dict(),
                "count": 2,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
            },
        )
        assert without_team.status_code == status.HTTP_201_CREATED, without_team.text
        assert "teamId" not in backend.launch_bodies[-1]
        assert "organizationId" not in backend.launch_bodies[-1]
        assert without_team.json()["run"]["teamId"] is None
        assert without_team.json()["run"]["organizationId"] is None

        # 3) Nil UUID teamId is rejected with 422.
        nil_team = client.post(
            launch_endpoint,
            headers=_LOOPBACK_HEADERS,
            json={
                "requestId": _REQUEST_ID,
                "prompt": "Nil team",
                "scope": _forge_scope_dict(),
                "count": 2,
                "provider": "claude",
                "modelId": "claude-opus-4-7",
                "effect": "high",
                "teamId": "00000000-0000-0000-0000-000000000000",
            },
        )
        assert nil_team.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 4) Direct Orchestration inspection preserves teamId when present and defaults to None when absent.
        inspected_with_team = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}",
            headers=_LOOPBACK_HEADERS,
        )
        assert inspected_with_team.status_code == status.HTTP_200_OK, inspected_with_team.text
        assert inspected_with_team.json()["run"]["teamId"] == _TEAM_ID

        backend.return_team_id_on_run = False
        inspected_without_team = client.get(
            f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_RUN_ID}",
            headers=_LOOPBACK_HEADERS,
        )
        assert inspected_without_team.status_code == status.HTTP_200_OK, inspected_without_team.text
        assert inspected_without_team.json()["run"]["teamId"] is None
