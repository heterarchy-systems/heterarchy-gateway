"""Contract tests for R2 unified MCP catalog and mechanical role-scope filtering."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

import app.console.application.mcp_registry.console_mcp_role_mount_app as mcp_role_mount_app
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.mcp_registry.console_mcp_dag_launch_app import (
    resolve_workspace_dag_run_mcp_context,
)
from app.console.application.mcp_registry.console_mcp_registry_app import (
    ConsoleMcpCatalogReadApplication,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    resolve_chat_runner_mcp_mount,
    resolve_role_mcp_mount,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_forbidden_gateway_admin_mcp_url,
)
from app.console.application.organization.console_org_ceo_room_context_app import (
    _resolve_ceo_mcp_mount,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpServerItem,
    ResolveMcpRoleMountRequest,
)
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpRoleScopeTargetEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.discussion_test_builder import write_executable as _write_executable
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema


def test_r2_role_mount_reports_only_runner_effective_mcp_servers() -> None:
    """Keep administrative MCP entries out of the worker-effective mount projection."""
    servers = [
        ConsoleMcpServerItem(
            serverId="heterarchy",
            displayName="Heterarchy Control Plane",
            transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
            command=None,
            args=[],
            url="http://127.0.0.1:7979/mcp",
            envKeys=[],
            pinnedTools=[],
            accessClass=McpAccessClassEnum.READ_ONLY,
            scope=McpScopeEnum.GLOBAL,
            workspaceIds=[],
            enabled=True,
            description="",
            updatedAtMs=1700000000000,
        ),
        ConsoleMcpServerItem(
            serverId="alexandria",
            displayName="Alexandria",
            transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
            command=None,
            args=[],
            url="http://127.0.0.1:8787/mcp",
            envKeys=[],
            pinnedTools=[],
            accessClass=McpAccessClassEnum.READ_ONLY,
            scope=McpScopeEnum.GLOBAL,
            workspaceIds=[],
            enabled=True,
            description="",
            updatedAtMs=1700000000000,
        ),
    ]
    result = resolve_role_mcp_mount(
        role=McpRoleScopeTargetEnum.WORKER,
        servers=servers,
        requested_server_ids=["heterarchy", "alexandria"],
    )
    assert [item.server_id for item in result.mounted_servers] == ["alexandria"]
    assert result.excluded_server_ids == ["heterarchy"]


def test_mcp_registry_probe_is_workspace_scoped_and_returns_only_closed_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe only one eligible persisted registration and keep Runner details private."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    workspace_id = "123e4567-e89b-12d3-a456-426614174000"
    other_workspace_id = "123e4567-e89b-12d3-a456-426614174001"
    probe_statuses = iter(("auth_pending", "unverified", "unavailable", "ready"))
    runner_failure_statuses = iter((status.HTTP_409_CONFLICT, status.HTTP_502_BAD_GATEWAY))
    runner_requests: list[str | None] = []

    def runner_handler(request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or request.url.path != (
            "/v1/mcp/servers/diagnostic-server/diagnostic-probe"
        ):
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})
        body = json.loads(request.content.decode("utf-8"))
        assert isinstance(body, dict)
        assert body["server_id"] == "diagnostic-server"
        assert body["workspace_ids"] == [workspace_id]
        assert "env" not in body
        assert "tool_names" not in body
        runner_requests.append(request.url.params.get("workspace_id"))
        try:
            probe_status = next(probe_statuses)
        except StopIteration:
            return httpx.Response(
                next(runner_failure_statuses),
                json={"detail": "private runner detail"},
            )
        return httpx.Response(
            status.HTTP_200_OK,
            json={
                "serverId": "diagnostic-server",
                "status": probe_status,
                "toolsCount": 0 if probe_status == "ready" else None,
            },
        )

    with GatewayTestClientBuilder().with_handler(runner_handler).build_client() as client:
        server_payload = {
            "serverId": "diagnostic-server",
            "transport": "streamable_http",
            "url": "http://127.0.0.1:8787/mcp",
            "accessClass": "read_only",
            "scope": "workspace",
            "workspaceIds": [workspace_id],
            "enabled": True,
        }
        registered = client.put(
            "/diagnostics/console/mcp-registry/diagnostic-server",
            json=server_payload,
        )
        assert registered.status_code == status.HTTP_200_OK, registered.text
        outside_scope = client.post(
            "/diagnostics/console/mcp-registry/diagnostic-server/probe",
            json={"workspaceId": other_workspace_id},
        )
        assert outside_scope.status_code == status.HTTP_200_OK, outside_scope.text
        assert outside_scope.json() == {
            "serverId": "diagnostic-server",
            "status": "not_synced",
            "toolsCount": None,
        }
        assert not runner_requests
        missing = client.post(
            "/diagnostics/console/mcp-registry/missing-server/probe",
            json={},
        )
        assert missing.status_code == status.HTTP_200_OK
        assert missing.json()["status"] == "not_synced"

        disabled_registered = client.put(
            "/diagnostics/console/mcp-registry/disabled-probe",
            json={
                **server_payload,
                "serverId": "disabled-probe",
                "enabled": False,
            },
        )
        assert disabled_registered.status_code == status.HTTP_200_OK, disabled_registered.text
        disabled_probe = client.post(
            "/diagnostics/console/mcp-registry/disabled-probe/probe",
            json={},
        )
        assert disabled_probe.status_code == status.HTTP_200_OK
        assert disabled_probe.json()["status"] == "disabled"
        assert not runner_requests

        for expected_status in ("auth_pending", "unverified", "unavailable", "ready"):
            probed = client.post(
                "/diagnostics/console/mcp-registry/diagnostic-server/probe",
                json={"workspaceId": workspace_id},
            )
            assert probed.status_code == status.HTTP_200_OK, probed.text
            assert probed.json() == {
                "serverId": "diagnostic-server",
                "status": expected_status,
                "toolsCount": 0 if expected_status == "ready" else None,
            }
            assert set(probed.json()) == {"serverId", "status", "toolsCount"}

        assert len(runner_requests) == 4
        assert runner_requests == [workspace_id] * 4
        stale_runner_config = client.post(
            "/diagnostics/console/mcp-registry/diagnostic-server/probe",
            json={"workspaceId": workspace_id},
        )
        assert stale_runner_config.status_code == status.HTTP_200_OK
        assert stale_runner_config.json()["status"] == "not_synced"
        upstream_failed = client.post(
            "/diagnostics/console/mcp-registry/diagnostic-server/probe",
            json={"workspaceId": workspace_id},
        )
        assert upstream_failed.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert "private runner detail" not in upstream_failed.text
        assert len(runner_requests) == 6

        admin_registered = client.put(
            "/diagnostics/console/mcp-registry/heterarchy",
            json={
                "serverId": "heterarchy",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:7979/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert admin_registered.status_code == status.HTTP_200_OK, admin_registered.text
        admin_probe = client.post(
            "/diagnostics/console/mcp-registry/heterarchy/probe",
            json={},
        )
        assert admin_probe.status_code == status.HTTP_200_OK
        assert admin_probe.json()["status"] == "not_synced"
        assert len(runner_requests) == 6


@pytest.mark.asyncio
async def test_runner_sync_does_not_clear_config_after_catalog_read_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Do not produce an empty Runner snapshot when the authoritative read fails."""

    async def no_excluded_root(*, session: AsyncSession) -> None:
        return None

    async def fail_catalog_read(*, session: AsyncSession) -> list[ConsoleMcpServerItem]:
        raise RuntimeError("controlled registry read failure")

    monkeypatch.setattr(
        mcp_role_mount_app,
        "load_stored_excluded_build_root",
        no_excluded_root,
    )
    monkeypatch.setattr(mcp_role_mount_app, "load_ordered_mcp_servers", fail_catalog_read)
    session = AsyncSession()
    try:
        with pytest.raises(RuntimeError, match="controlled registry read failure"):
            await mcp_role_mount_app.resolve_chat_runner_mcp_mount(
                session=session,
                workspace_id=None,
                approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY,
                configured_cli_paths={},
            )
    finally:
        await session.close()


def test_r2_mcp_registry_validation_secret_redaction_and_role_scope_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce input/transport/secret/URL/envKey validation and role-scope isolation fail-closed."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    invalid_put_cases: dict[str, tuple[str, JsonObject, int]] = {
        "secret_in_env_keys": (
            "alexandria",
            {
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "https://127.0.0.1:8787/mcp",
                "envKeys": ["ALEXANDRIA_TOKEN=super-secret-value"],
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ),
        "stdio_with_url": (
            "bad-stdio",
            {
                "serverId": "bad-stdio",
                "transport": "stdio",
                "url": "https://127.0.0.1:8000/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ),
        "http_with_command": (
            "bad-http",
            {
                "serverId": "bad-http",
                "transport": "streamable_http",
                "command": "npx",
                "url": "https://127.0.0.1:8000/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ),
        "malformed_put_id": (
            "BAD_UPPER",
            {
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_400_BAD_REQUEST,
        ),
        "path_payload_mismatch": (
            "other-id",
            {
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_400_BAD_REQUEST,
        ),
        "oversized_arg": (
            "oversized-arg",
            {
                "serverId": "oversized-arg",
                "transport": "stdio",
                "command": "uvx",
                "args": ["x" * 513],
                "accessClass": "read_only",
                "enabled": True,
            },
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ),
        **{
            f"rejected_url_{idx}": (
                "bad-url",
                {
                    "serverId": "bad-url",
                    "transport": "streamable_http",
                    "url": bad_url,
                    "accessClass": "read_only",
                    "enabled": True,
                },
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
            for idx, bad_url in enumerate(
                (
                    "https://user:supersecret@mcp.example.com/mcp",
                    "http://mcp.example.com/mcp",
                    "https://mcp.example.com/mcp?q='quote'",
                    "HTTP://127.0.0.1:8787/mcp",
                )
            )
        },
        **{
            f"rejected_env_{key}": (
                "bad-env",
                {
                    "serverId": "bad-env",
                    "transport": "stdio",
                    "command": "uvx",
                    "args": ["mcp-tool"],
                    "envKeys": [key],
                    "accessClass": "read_only",
                    "enabled": True,
                },
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
            for key in ("LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "PATH", "TMPDIR", "alexandria_token")
        },
    }

    with GatewayTestClientBuilder().build_client() as client:
        for case_name, (slug, payload, expected_status) in invalid_put_cases.items():
            resp = client.put(f"/diagnostics/console/mcp-registry/{slug}", json=payload)
            assert resp.status_code == expected_status, (case_name, resp.text)

        assert (
            client.delete("/diagnostics/console/mcp-registry/INVALID%20ID!").status_code
            == status.HTTP_400_BAD_REQUEST
        )
        assert (
            client.post(
                "/diagnostics/console/mcp-registry/resolve-role-mount",
                json={"role": "WORKER", "requestedServerIds": ["BAD UPPER!"]},
            ).status_code
            == status.HTTP_422_UNPROCESSABLE_CONTENT
        )

        # Register read_only, write_capable, disabled, loopback/https variants cleanly.
        registrations: dict[str, JsonObject] = {
            "alexandria": {
                "serverId": "alexandria",
                "displayName": "Alexandria Knowledge Base",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "envKeys": ["ALEXANDRIA_TOKEN"],
                "accessClass": "read_only",
                "enabled": True,
                "description": "Read-only project memory search.",
            },
            "github-write": {
                "serverId": "github-write",
                "displayName": "GitHub Repo Writer",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-github"],
                "envKeys": ["GITHUB_TOKEN"],
                "accessClass": "write_capable",
                "enabled": True,
                "description": "Write-capable external PR/issue tool.",
            },
            "disabled-ro": {
                "serverId": "disabled-ro",
                "transport": "stdio",
                "command": "uvx",
                "args": ["mcp-disabled"],
                "accessClass": "read_only",
                "enabled": False,
            },
        }
        for slug, payload in registrations.items():
            ok = client.put(f"/diagnostics/console/mcp-registry/{slug}", json=payload)
            assert ok.status_code == status.HTTP_200_OK, (slug, ok.text)

        listing = client.get("/diagnostics/console/mcp-registry")
        assert listing.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in listing.json()["servers"]] == [
            "alexandria",
            "disabled-ro",
            "github-write",
        ]

        for ro_role in ("RESEARCHER", "COORDINATOR", "REVIEWER", "VERIFIER", "SYNTHESIZER"):
            resolved = client.post(
                "/diagnostics/console/mcp-registry/resolve-role-mount",
                json={"role": ro_role},
            )
            assert resolved.status_code == status.HTTP_200_OK, (ro_role, resolved.text)
            body = resolved.json()
            assert body["readOnlyEnforced"] is True
            assert [s["serverId"] for s in body["mountedServers"]] == ["alexandria"]
            assert body["excludedServerIds"] == ["disabled-ro", "github-write"]
            assert body["mcpProfileHash"].startswith("sha256:")

            explicit_forbidden = client.post(
                "/diagnostics/console/mcp-registry/resolve-role-mount",
                json={"role": ro_role, "requestedServerIds": ["alexandria", "github-write"]},
            )
            assert explicit_forbidden.status_code == status.HTTP_403_FORBIDDEN, ro_role
            assert explicit_forbidden.json()["code"] == "MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE"

        for rw_role in ("WORKER", "HELPER", "chat"):
            allowed = client.post(
                "/diagnostics/console/mcp-registry/resolve-role-mount",
                json={"role": rw_role, "requestedServerIds": ["alexandria", "github-write"]},
            )
            assert allowed.status_code == status.HTTP_200_OK, (rw_role, allowed.text)
            assert allowed.json()["readOnlyEnforced"] is False
            assert [s["serverId"] for s in allowed.json()["mountedServers"]] == [
                "alexandria",
                "github-write",
            ]

        deleted = client.delete("/diagnostics/console/mcp-registry/disabled-ro")
        assert deleted.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in deleted.json()["servers"]] == [
            "alexandria",
            "github-write",
        ]

        for slug, ok_url in (
            ("loopback-localhost", "http://localhost:8787/mcp"),
            ("loopback-v6", "http://[::1]:8787/mcp"),
            ("remote-https", "https://mcp.example.com/mcp"),
        ):
            ok_resp = client.put(
                f"/diagnostics/console/mcp-registry/{slug}",
                json={
                    "serverId": slug,
                    "transport": "streamable_http",
                    "url": ok_url,
                    "accessClass": "read_only",
                    "enabled": True,
                },
            )
            assert ok_resp.status_code == status.HTTP_200_OK, (slug, ok_resp.text)


def _register_project(
    *,
    client: TestClient,
    project_id: str,
    display_name: str,
    host_path: Path,
) -> str:
    """Register one local Console project and return its canonical workspace_id."""
    host_path.mkdir(parents=True, exist_ok=True)
    resp = client.post(
        "/diagnostics/console/projects",
        json={
            "project_id": project_id,
            "display_name": display_name,
            "host_path": str(host_path),
        },
    )
    assert resp.status_code == status.HTTP_200_OK, resp.text
    for item in resp.json()["projects"]:
        if item["project_id"] == project_id:
            return str(item["workspace_id"])
    raise AssertionError(f"project {project_id} missing from projects response")


@dataclass(slots=True)
class _McpSyncRunnerRecorder:
    """Capture Runner CLI config sync payloads and chat run payloads."""

    cli_config_puts: list[JsonObject] = field(default_factory=list)
    run_posts: list[JsonObject] = field(default_factory=list)
    stream_posts: list[JsonObject] = field(default_factory=list)
    mcp_config: list[JsonValue] = field(default_factory=list)
    fail_config_puts: bool = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Handle mock Runner CLI config, settings, sync run, and SSE stream requests."""
        raw: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        body: JsonObject = raw if isinstance(raw, dict) else {}
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            self.cli_config_puts.append(body)
            if self.fail_config_puts:
                return httpx.Response(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    json={"code": "SYNTHETIC_RUNNER_UNAVAILABLE"},
                )
            incoming_mcp = body.get("mcp_servers")
            if isinstance(incoming_mcp, list):
                self.mcp_config = list(incoming_mcp)
            return httpx.Response(status.HTTP_200_OK, json=body)
        if request.method == "GET" and request.url.path == "/v1/cli/settings":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"tools": [], "detected_at_ms": 1700000000000},
            )
        if request.method == "POST" and request.url.path == "/v1/runs":
            self.run_posts.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": body["run_id"],
                    "provider": body["provider"],
                    "model_id": body["model_id"],
                    "effect": body["effect"],
                    "workspace_bound": bool(body.get("workspace_path")),
                    "execution_status": "completed",
                    "error_code": None,
                    "diagnostic": None,
                    "exit_code": 0,
                    "reply": "Scoped reply",
                    "reasoning_summary": None,
                    "events": [
                        {
                            "sequence": 1,
                            "event_type": "turn.completed",
                            "item_type": None,
                            "status": "completed",
                        }
                    ],
                    "pid": 4242,
                    "pgid": 4242,
                    "boot_id": "boot-test",
                    "process_start_time": "2026-12-14T00:00:00Z",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "latency_ms": 10,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            self.stream_posts.append(body)
            final_payload: JsonObject = {
                "run_id": body["run_id"],
                "provider": body["provider"],
                "model_id": body["model_id"],
                "effect": body["effect"],
                "workspace_bound": bool(body.get("workspace_path")),
                "execution_status": "completed",
                "error_code": None,
                "diagnostic": None,
                "exit_code": 0,
                "reply": "Scoped stream reply",
                "reasoning_summary": None,
                "events": [
                    {
                        "sequence": 1,
                        "event_type": "turn.completed",
                        "item_type": None,
                        "status": "completed",
                    }
                ],
                "pid": 4242,
                "pgid": 4242,
                "boot_id": "boot-test",
                "process_start_time": "2026-12-14T00:00:00Z",
                "stdout_truncated": False,
                "stderr_truncated": False,
                "latency_ms": 10,
            }
            sse = f"event: final\ndata: {json.dumps(final_payload)}\n\n"
            return httpx.Response(
                status.HTTP_200_OK,
                content=sse.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})


def test_r2_mcp_registry_workspace_scope_validation_filtering_and_two_stage_mount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce 2-tier scope validation, workspace filtering, bare command resolution, and 2-stage role mount."""
    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    resolved_bin = _write_executable(directory=local_bin, name="codegraph-test-bin")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    ws_herterarchy = "11111111-1111-4111-8111-111111111111"
    ws_sky = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    ws_sky_upper = "2D89DDCA-C911-4263-BD0A-B3322EE6D9EF"
    ws_other = "33333333-3333-4333-8333-333333333333"

    with GatewayTestClientBuilder().build_client() as client:
        # 1. Invalid scope/workspaceIds combinations fail closed 422.
        bad_global = client.put(
            "/diagnostics/console/mcp-registry/bad-global",
            json={
                "serverId": "bad-global",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "read_only",
                "enabled": True,
                "scope": "global",
                "workspaceIds": [ws_sky],
            },
        )
        assert bad_global.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        bad_ws_id_cases: tuple[list[str], ...] = (
            [],
            ["00000000-0000-0000-0000-000000000000"],
            [ws_sky, ws_sky_upper],
            ["not-a-uuid"],
        )
        for bad_ws_ids in bad_ws_id_cases:
            bad_ws = client.put(
                "/diagnostics/console/mcp-registry/bad-ws",
                json={
                    "serverId": "bad-ws",
                    "transport": "streamable_http",
                    "url": "https://skybackcraft.store/mcp",
                    "accessClass": "read_only",
                    "enabled": True,
                    "scope": "workspace",
                    "workspaceIds": bad_ws_ids,
                },
            )
            assert bad_ws.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_ws_ids

        # 2. Register global + workspace servers + bare stdio PATH resolution.
        put_alex = client.put(
            "/diagnostics/console/mcp-registry/alexandria",
            json={
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert put_alex.status_code == status.HTTP_200_OK
        alex_item = put_alex.json()["servers"][0]
        assert alex_item["scope"] == "global"
        assert alex_item["workspaceIds"] == []

        # Uppercase workspace UUID normalizes to canonical lowercase.
        put_sky = client.put(
            "/diagnostics/console/mcp-registry/sky-backcraft",
            json={
                "serverId": "sky-backcraft",
                "transport": "streamable_http",
                "url": "https://skybackcraft.store/mcp",
                "accessClass": "read_only",
                "enabled": True,
                "scope": "workspace",
                "workspaceIds": [ws_sky_upper],
            },
        )
        assert put_sky.status_code == status.HTTP_200_OK, put_sky.text
        sky_item = next(s for s in put_sky.json()["servers"] if s["serverId"] == "sky-backcraft")
        assert sky_item["scope"] == "workspace"
        assert sky_item["workspaceIds"] == [ws_sky]

        put_ws_writer = client.put(
            "/diagnostics/console/mcp-registry/sky-writer",
            json={
                "serverId": "sky-writer",
                "transport": "stdio",
                "command": "codegraph-test-bin",
                "args": ["--stdio"],
                "accessClass": "write_capable",
                "enabled": True,
                "scope": "workspace",
                "workspaceIds": [ws_sky],
            },
        )
        assert put_ws_writer.status_code == status.HTTP_200_OK, put_ws_writer.text
        writer_item = next(
            s for s in put_ws_writer.json()["servers"] if s["serverId"] == "sky-writer"
        )
        assert writer_item["command"] == str(resolved_bin.resolve())

        put_other = client.put(
            "/diagnostics/console/mcp-registry/other-mock",
            json={
                "serverId": "other-mock",
                "transport": "stdio",
                "command": "nonexistent-mock-mcp-cmd",
                "accessClass": "read_only",
                "enabled": True,
                "scope": "workspace",
                "workspaceIds": [ws_other],
            },
        )
        assert put_other.status_code == status.HTTP_200_OK
        other_item = next(s for s in put_other.json()["servers"] if s["serverId"] == "other-mock")
        assert other_item["command"] == "nonexistent-mock-mcp-cmd"

        # 3. GET ?workspaceId=... filters servers and produces scoped catalogProfileHash.
        all_listing = client.get("/diagnostics/console/mcp-registry")
        sky_listing = client.get(f"/diagnostics/console/mcp-registry?workspaceId={ws_sky}")
        her_listing = client.get(f"/diagnostics/console/mcp-registry?workspaceId={ws_herterarchy}")
        assert all_listing.status_code == status.HTTP_200_OK
        assert sky_listing.status_code == status.HTTP_200_OK
        assert her_listing.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in sky_listing.json()["servers"]] == [
            "alexandria",
            "sky-backcraft",
            "sky-writer",
        ]
        assert [s["serverId"] for s in her_listing.json()["servers"]] == ["alexandria"]
        assert sky_listing.json()["catalogProfileHash"] != her_listing.json()["catalogProfileHash"]

        # 4. Stage 1 (Workspace Scope) + Stage 2 (Enabled & Role) on resolve-role-mount.
        mount_none = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "WORKER"},
        )
        assert mount_none.status_code == status.HTTP_200_OK
        assert mount_none.json()["workspaceId"] is None
        assert [s["serverId"] for s in mount_none.json()["mountedServers"]] == ["alexandria"]
        assert mount_none.json()["outOfScopeServerIds"] == [
            "other-mock",
            "sky-backcraft",
            "sky-writer",
        ]

        mount_her = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "WORKER", "workspaceId": ws_herterarchy},
        )
        assert mount_her.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in mount_her.json()["mountedServers"]] == ["alexandria"]
        assert mount_her.json()["outOfScopeServerIds"] == [
            "other-mock",
            "sky-backcraft",
            "sky-writer",
        ]

        non_canonical_ws = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "WORKER", "workspaceId": ws_sky_upper},
        )
        assert non_canonical_ws.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        mount_sky_worker = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "WORKER", "workspaceId": ws_sky},
        )
        assert mount_sky_worker.status_code == status.HTTP_200_OK
        assert mount_sky_worker.json()["workspaceId"] == ws_sky
        assert [s["serverId"] for s in mount_sky_worker.json()["mountedServers"]] == [
            "alexandria",
            "sky-backcraft",
            "sky-writer",
        ]
        assert mount_sky_worker.json()["outOfScopeServerIds"] == ["other-mock"]
        assert mount_sky_worker.json()["excludedServerIds"] == []

        mount_sky_ro = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "RESEARCHER", "workspaceId": ws_sky},
        )
        assert mount_sky_ro.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in mount_sky_ro.json()["mountedServers"]] == [
            "alexandria",
            "sky-backcraft",
        ]
        assert mount_sky_ro.json()["outOfScopeServerIds"] == ["other-mock"]
        assert mount_sky_ro.json()["excludedServerIds"] == ["sky-writer"]

        # Explicit out-of-scope request fails closed with 403 MCP_WORKSPACE_SCOPE_FORBIDDEN.
        explicit_oos = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={
                "role": "WORKER",
                "workspaceId": ws_herterarchy,
                "requestedServerIds": ["alexandria", "sky-backcraft"],
            },
        )
        assert explicit_oos.status_code == status.HTTP_403_FORBIDDEN
        assert explicit_oos.json()["code"] == "MCP_WORKSPACE_SCOPE_FORBIDDEN"

        # Explicit write_capable in-scope on read-only role fails 403 MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE.
        explicit_rw = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={
                "role": "REVIEWER",
                "workspaceId": ws_sky,
                "requestedServerIds": ["sky-backcraft", "sky-writer"],
            },
        )
        assert explicit_rw.status_code == status.HTTP_403_FORBIDDEN
        assert explicit_rw.json()["code"] == "MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE"


def test_r2_mcp_registry_one_click_discovery_redaction_normalization_and_workspace_affinity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Discover built-in, Codex, Antigravity, and workspace configs safely with smart affinity."""
    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    runnable_plugin_cmd = _write_executable(
        directory=fake_home / ".gemini" / "config" / "plugins" / "agy-sample" / "bin",
        name="plugin-mcp",
    )
    _write_executable(directory=local_bin, name="codegraph")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    # Codex config (~/.codex/config.toml)
    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        "\n".join(
            [
                "[mcp_servers.openaiDeveloperDocs]",
                'url = "https://developers.openai.com/mcp"',
                "",
                "[mcp_servers.sky-backcraft]",
                'url = "https://skybackcraft.store/mcp"',
                'env_vars = ["SKY_API_REGION"]',
                "",
                "[mcp_servers.sky-backcraft.env]",
                'SKY_TOKEN = "secret-sky-token-never-expose"',
                'LD_PRELOAD = "/tmp/evil.so"',
                "",
                "[mcp_servers.alexandria]",
                'url = "http://127.0.0.1:8787/mcp"',
                "",
                "[mcp_servers.bad-remote]",
                'url = "http://insecure.example.com/mcp"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    # Antigravity global + plugin configs
    agy_cfg = fake_home / ".gemini" / "antigravity" / "mcp_config.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)
    agy_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codegraph": {
                        "command": "codegraph",
                        "args": ["serve"],
                        "env": {"GRAPH_TOKEN": "secret-graph-token"},
                    },
                    "plugin-only-skip": {"enabled": True},
                }
            }
        ),
        encoding="utf-8",
    )
    plugin_dir = runnable_plugin_cmd.parent.parent
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agy-sample": {
                        "command": "${PLUGIN_ROOT}/bin/plugin-mcp",
                        "args": ["--root", "${PLUGIN_ROOT}"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    projects_root = tmp_path / "projects"
    proj_herterarchy = projects_root / "herterarchy"
    proj_sky = projects_root / "sky-backcraft"
    proj_alex = projects_root / "heterarchy-alexandria"
    proj_sky.mkdir(parents=True, exist_ok=True)
    (proj_sky / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "local-sky-db": {
                        "command": "codegraph",
                        "args": ["--workspace", "sky"],
                        "env": {"DB_PASSWORD": "secret-db-password"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    ws_herterarchy = "11111111-1111-4111-8111-111111111111"
    ws_sky = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    ws_alex = "44444444-4444-4444-8444-444444444444"

    with GatewayTestClientBuilder().build_client() as client:
        _register_project(
            client=client,
            project_id=ws_herterarchy,
            display_name="herterarchy",
            host_path=proj_herterarchy,
        )
        _register_project(
            client=client,
            project_id=ws_sky,
            display_name="sky-backcraft",
            host_path=proj_sky,
        )
        _register_project(
            client=client,
            project_id=ws_alex,
            display_name="heterarchy-alexandria",
            host_path=proj_alex,
        )

        # Default GET omits discovered candidates.
        default_resp = client.get("/diagnostics/console/mcp-registry")
        assert default_resp.status_code == status.HTTP_200_OK
        assert default_resp.json()["discoveredCandidates"] == []

        # includeDiscovered=true discovers all safe candidates.
        disc_resp = client.get("/diagnostics/console/mcp-registry?includeDiscovered=true")
        assert disc_resp.status_code == status.HTTP_200_OK, disc_resp.text
        raw_text = disc_resp.text
        for forbidden_secret in (
            "secret-sky-token-never-expose",
            "secret-graph-token",
            "secret-db-password",
        ):
            assert forbidden_secret not in raw_text

        by_id = {item["serverId"]: item for item in disc_resp.json()["discoveredCandidates"]}

        assert by_id["heterarchy"]["source"] == "heterarchy_builtin"
        assert by_id["heterarchy"]["url"] == "http://127.0.0.1:7979/mcp"
        assert by_id["heterarchy"]["suggestedScope"] == "global"
        assert by_id["heterarchy"]["alreadyRegistered"] is False
        assert by_id["heterarchy"]["importable"] is True

        assert "openaideveloperdocs" in by_id
        assert by_id["openaideveloperdocs"]["source"] == "codex_global"
        assert by_id["openaideveloperdocs"]["suggestedScope"] == "global"

        # Smart workspace affinity matches sky-backcraft -> ws_sky, redacts secrets, drops LD_PRELOAD.
        assert by_id["sky-backcraft"]["suggestedScope"] == "workspace"
        assert by_id["sky-backcraft"]["suggestedWorkspaceIds"] == [ws_sky]
        assert by_id["sky-backcraft"]["envKeys"] == ["SKY_TOKEN", "SKY_API_REGION"]
        assert by_id["sky-backcraft"]["importable"] is True

        # Core platform slugs stay global even when matching project folders exist.
        assert by_id["alexandria"]["suggestedScope"] == "global"
        assert by_id["alexandria"]["suggestedWorkspaceIds"] == []

        # Insecure remote http URL is flagged non-importable cleanly.
        assert by_id["bad-remote"]["importable"] is False
        assert by_id["bad-remote"]["unimportableReason"]

        # Antigravity plugin expands ${PLUGIN_ROOT} and resolves bare stdio binary.
        assert by_id["agy-sample"]["source"] == "antigravity_global"
        assert by_id["agy-sample"]["command"] == str(runnable_plugin_cmd.resolve())
        assert by_id["agy-sample"]["args"] == ["--root", str(plugin_dir)]

        # Workspace-local .mcp.json sets workspace_config + ws_sky.
        assert by_id["local-sky-db"]["source"] == "workspace_config"
        assert by_id["local-sky-db"]["suggestedScope"] == "workspace"
        assert by_id["local-sky-db"]["suggestedWorkspaceIds"] == [ws_sky]
        assert by_id["local-sky-db"]["envKeys"] == ["DB_PASSWORD"]

        assert "plugin-only-skip" not in by_id

        # Registering openaideveloperdocs flips alreadyRegistered on next discovery read.
        put_docs = client.put(
            "/diagnostics/console/mcp-registry/openaideveloperdocs",
            json={
                "serverId": "openaideveloperdocs",
                "displayName": "OpenAI Developer Docs",
                "transport": "streamable_http",
                "url": by_id["openaideveloperdocs"]["url"],
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert put_docs.status_code == status.HTTP_200_OK
        refreshed = client.get("/diagnostics/console/mcp-registry?includeDiscovered=true")
        refreshed_by_id = {
            item["serverId"]: item for item in refreshed.json()["discoveredCandidates"]
        }
        assert refreshed_by_id["openaideveloperdocs"]["alreadyRegistered"] is True


def test_r2_mcp_runner_live_sync_preserves_servers_and_chat_forwards_scoped_mount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync Runner mcp_servers on mutations, preserve on settings updates, and forward Chat policy."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.setenv("GATEWAY_CONSOLE_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)

    codex_bin = _write_executable(directory=tmp_path / "cli_bin", name="codex")
    sky_mcp_bin = _write_executable(directory=tmp_path / "mcp_bin", name="sky-mcp")
    recorder = _McpSyncRunnerRecorder()

    ws_sky = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    ws_other = "33333333-3333-4333-8333-333333333333"

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(recorder.handle)
        .with_runner_config_handler(recorder.handle)
        .build_client() as client
    ):
        assert (
            client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "codex", "path": str(codex_bin)},
            ).status_code
            == status.HTTP_200_OK
        )

        # Registering only a non-runnable mock stdio server keeps mcp_mount_policy omitted in Chat.
        assert (
            client.put(
                "/diagnostics/console/mcp-registry/mock-only",
                json={
                    "serverId": "mock-only",
                    "transport": "stdio",
                    "command": "mock-uninstalled-binary",
                    "accessClass": "read_only",
                    "enabled": True,
                },
            ).status_code
            == status.HTTP_200_OK
        )
        assert recorder.cli_config_puts[-1].get("mcp_servers") == []

        legacy_chat = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-legacy-no-sync-mcp",
                "workspace_id": ws_sky,
                "message": "Ping",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert legacy_chat.status_code == status.HTTP_200_OK
        assert recorder.run_posts[-1]["mcp_mount_policy"] == {
            "server_ids": [],
            "require_read_only_mcp": True,
        }

        # Register sync-eligible global HTTP (ro + rw) and workspace runnable stdio MCP servers.
        assert (
            client.put(
                "/diagnostics/console/mcp-registry/alexandria",
                json={
                    "serverId": "alexandria",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8787/mcp",
                    "accessClass": "read_only",
                    "enabled": True,
                },
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            client.put(
                "/diagnostics/console/mcp-registry/sky-cli",
                json={
                    "serverId": "sky-cli",
                    "transport": "stdio",
                    "command": str(sky_mcp_bin),
                    "args": ["--serve"],
                    "accessClass": "read_only",
                    "enabled": True,
                    "scope": "workspace",
                    "workspaceIds": [ws_sky],
                },
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            client.put(
                "/diagnostics/console/mcp-registry/writer-http",
                json={
                    "serverId": "writer-http",
                    "transport": "streamable_http",
                    "url": "https://writer.example.com/mcp",
                    "accessClass": "write_capable",
                    "enabled": True,
                },
            ).status_code
            == status.HTTP_200_OK
        )

        last_sync = recorder.cli_config_puts[-1]
        synced_servers = last_sync.get("mcp_servers")
        assert isinstance(synced_servers, list)
        synced_by_id = {
            str(item["server_id"]): item for item in synced_servers if isinstance(item, dict)
        }
        assert list(synced_by_id) == ["alexandria", "sky-cli", "writer-http"]
        assert synced_by_id["alexandria"]["scope"] == "global"
        assert synced_by_id["alexandria"]["workspace_ids"] == []
        assert synced_by_id["sky-cli"]["scope"] == "workspace"
        assert synced_by_id["sky-cli"]["workspace_ids"] == [ws_sky]
        assert synced_by_id["writer-http"]["scope"] == "global"
        assert synced_by_id["writer-http"]["workspace_ids"] == []

        # Runtime settings / CLI config sync preserves persisted mcp_servers.
        puts_before_settings = len(recorder.cli_config_puts)
        assert (
            client.put(
                "/diagnostics/console/runtime-settings",
                headers={"host": "127.0.0.1:7979"},
                json={"public_domain": "mcp.example.com"},
            ).status_code
            == status.HTTP_200_OK
        )
        assert len(recorder.cli_config_puts) > puts_before_settings
        preserved = recorder.cli_config_puts[-1].get("mcp_servers")
        assert isinstance(preserved, list)
        assert [item["server_id"] for item in preserved if isinstance(item, dict)] == [
            "alexandria",
            "sky-cli",
            "writer-http",
        ]

        # Workspace-write chat in ws_sky mounts all in-scope servers cleanly.
        chat_sky = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-sky-rw",
                "workspace_id": ws_sky,
                "approval_mode": "workspace-write",
                "message": "Run scoped task",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert chat_sky.status_code == status.HTTP_200_OK
        sky_run_req = recorder.run_posts[-1]
        assert sky_run_req["mcp_mount_policy"] == {
            "server_ids": ["alexandria", "sky-cli", "writer-http"],
            "require_read_only_mcp": False,
        }
        assert str(sky_run_req["mcp_profile_hash"]).startswith("sha256:")

        # Read-only chat in ws_other excludes sky-cli (workspace) AND writer-http (write_capable).
        chat_other_ro = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-other-ro",
                "workspace_id": ws_other,
                "approval_mode": "read-only",
                "message": "Inspect read-only",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert chat_other_ro.status_code == status.HTTP_200_OK
        other_run_req = recorder.run_posts[-1]
        assert other_run_req["mcp_mount_policy"] == {
            "server_ids": ["alexandria"],
            "require_read_only_mcp": True,
        }

        # Streaming chat in ws_sky with read-only approval forwards scoped read-only mount.
        stream_resp = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "chat-sky-stream-ro",
                "workspace_id": ws_sky,
                "approval_mode": "read-only",
                "message": "Stream scoped task",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert stream_resp.status_code == status.HTTP_200_OK
        stream_req = recorder.stream_posts[-1]
        assert stream_req["mcp_mount_policy"] == {
            "server_ids": ["alexandria", "sky-cli"],
            "require_read_only_mcp": True,
        }
        assert str(stream_req["mcp_profile_hash"]).startswith("sha256:")

        # Deleting all sync-eligible servers updates Runner with empty mcp_servers [].
        for server_id in ("alexandria", "sky-cli", "writer-http", "mock-only"):
            del_resp = client.delete(f"/diagnostics/console/mcp-registry/{server_id}")
            assert del_resp.status_code == status.HTTP_200_OK
        assert recorder.cli_config_puts[-1].get("mcp_servers") == []


def test_mcp_pins_round_trip_preserve_unrelated_edits_and_retry_failed_delete_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.setenv("GATEWAY_CONSOLE_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)

    mcp_bin = _write_executable(directory=tmp_path / "mcp_bin", name="pin-mcp")
    recorder = _McpSyncRunnerRecorder()
    workspace_a = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    workspace_b = "33333333-3333-4333-8333-333333333333"
    pin = {"toolName": "read_status", "inputSchemaHash": "a" * 64, "access": "READ"}
    body: JsonObject = {
        "serverId": "reviewed-local",
        "transport": "stdio",
        "command": str(mcp_bin),
        "args": ["--serve"],
        "accessClass": "read_only",
        "scope": "workspace",
        "workspaceIds": [workspace_a],
        "enabled": True,
        "pinnedTools": [pin],
    }

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(recorder.handle)
        .with_runner_config_handler(recorder.handle)
        .build_client() as client
    ):
        created = client.put("/diagnostics/console/mcp-registry/reviewed-local", json=body)
        assert created.status_code == status.HTTP_200_OK, created.text
        created_item = created.json()["servers"][0]
        assert created.json()["runnerSyncStatus"] == "applied"
        assert created.json()["runnerSyncSnapshotHash"].startswith("sha256:")
        assert created_item["pinnedTools"] == [pin]
        assert recorder.mcp_config[0]["pinned_tools"] == [
            {"tool_name": "read_status", "input_schema_hash": "a" * 64, "access": "READ"}
        ]

        moved_without_review = dict(body)
        moved_without_review.pop("pinnedTools")
        moved_without_review["workspaceIds"] = [workspace_b]
        rejected = client.put(
            "/diagnostics/console/mcp-registry/reviewed-local",
            json=moved_without_review,
        )
        assert rejected.status_code == status.HTTP_409_CONFLICT

        moved = dict(moved_without_review)
        moved["pinnedTools"] = [pin]
        moved_response = client.put(
            "/diagnostics/console/mcp-registry/reviewed-local",
            json=moved,
        )
        assert moved_response.status_code == status.HTTP_200_OK, moved_response.text
        assert moved_response.json()["runnerSyncStatus"] == "applied"
        assert moved_response.json()["servers"][0]["pinnedTools"] == [pin]
        assert recorder.mcp_config[0]["workspace_ids"] == [workspace_b]
        assert recorder.mcp_config[0]["pinned_tools"] == [
            {"tool_name": "read_status", "input_schema_hash": "a" * 64, "access": "READ"}
        ]

        disabled = dict(moved)
        disabled.pop("pinnedTools")
        disabled["enabled"] = False
        disabled_response = client.put(
            "/diagnostics/console/mcp-registry/reviewed-local",
            json=disabled,
        )
        assert disabled_response.status_code == status.HTTP_200_OK, disabled_response.text
        assert disabled_response.json()["servers"][0]["pinnedTools"] == [pin]
        assert recorder.mcp_config[0]["enabled"] is False
        assert recorder.mcp_config[0]["pinned_tools"][0]["tool_name"] == "read_status"

        recorder.fail_config_puts = True
        failed_delete = client.delete("/diagnostics/console/mcp-registry/reviewed-local")
        assert failed_delete.status_code == status.HTTP_200_OK
        assert failed_delete.json()["runnerSyncStatus"] == "pending"
        assert recorder.mcp_config[0]["server_id"] == "reviewed-local"
        recorder.fail_config_puts = False

        retry_delete = client.delete("/diagnostics/console/mcp-registry/reviewed-local")
        assert retry_delete.status_code == status.HTTP_200_OK
        assert retry_delete.json()["runnerSyncStatus"] == "applied"
        assert retry_delete.json()["runnerSyncSnapshotHash"] is not None
        assert recorder.mcp_config == []

        catalog_read = client.get("/diagnostics/console/mcp-registry")
        assert catalog_read.status_code == status.HTTP_200_OK
        assert catalog_read.json()["runnerSyncStatus"] == "not_checked"
        assert catalog_read.json()["runnerSyncSnapshotHash"] is None


def test_mcp_pin_validation_rejects_access_duplicates_and_unsupported_https(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with GatewayTestClientBuilder().build_client() as client:
        base: JsonObject = {
            "transport": "stdio",
            "command": "/bin/echo",
            "accessClass": "read_only",
            "enabled": True,
        }
        write_pin = {
            "toolName": "write_item",
            "inputSchemaHash": "b" * 64,
            "access": "WRITE",
        }
        mismatch = client.put(
            "/diagnostics/console/mcp-registry/mcp-pin-mismatch",
            json={"serverId": "mcp-pin-mismatch", **base, "pinnedTools": [write_pin]},
        )
        assert mismatch.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        duplicate_pin = {
            "toolName": "read_status",
            "inputSchemaHash": "a" * 64,
            "access": "READ",
        }
        duplicate = client.put(
            "/diagnostics/console/mcp-registry/mcp-pin-duplicate",
            json={
                "serverId": "mcp-pin-duplicate",
                **base,
                "pinnedTools": [duplicate_pin, dict(duplicate_pin, inputSchemaHash="c" * 64)],
            },
        )
        assert duplicate.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        https = client.put(
            "/diagnostics/console/mcp-registry/mcp-pin-https",
            json={
                "serverId": "mcp-pin-https",
                "transport": "streamable_http",
                "url": "https://mcp.example.test/mcp",
                "accessClass": "read_only",
                "enabled": True,
                "pinnedTools": [duplicate_pin],
            },
        )
        assert https.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_mcp_registry_does_not_treat_wrong_runner_echo_as_applied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    reply_cases: dict[str, tuple[int, JsonObject]] = {
        "empty_servers": (status.HTTP_200_OK, {"mcp_servers": []}),
        "missing_servers_key": (status.HTTP_200_OK, {"ok": True}),
        "not_found": (status.HTTP_404_NOT_FOUND, {"code": "NOT_FOUND"}),
    }
    current_reply: list[tuple[int, JsonObject]] = [(status.HTTP_200_OK, {"mcp_servers": []})]

    def runner_config_handler(_request: httpx.Request) -> httpx.Response:
        code, body = current_reply[0]
        return httpx.Response(code, json=body)

    with (
        GatewayTestClientBuilder()
        .with_runner_config_handler(runner_config_handler)
        .build_client() as client
    ):
        for case_name, reply in reply_cases.items():
            current_reply[0] = reply
            response = client.put(
                "/diagnostics/console/mcp-registry/mcp-readback-check",
                json={
                    "serverId": "mcp-readback-check",
                    "transport": "stdio",
                    "command": "/bin/echo",
                    "accessClass": "read_only",
                    "enabled": True,
                },
            )
            assert response.status_code == status.HTTP_200_OK, case_name
            assert response.json()["servers"][0]["serverId"] == "mcp-readback-check", case_name
            assert response.json()["runnerSyncStatus"] == "pending", case_name
            assert response.json()["runnerSyncSnapshotHash"].startswith("sha256:"), case_name


def test_mcp_sync_failure_blocks_chat_and_stream_launches_with_stale_runner_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.setenv("GATEWAY_CONSOLE_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    recorder = _McpSyncRunnerRecorder(
        mcp_config=[
            {
                "server_id": "stale-runner-registration",
                "transport": "stdio",
                "command": "/bin/echo",
                "args": [],
                "access_class": "read_only",
                "scope": "global",
                "workspace_ids": [],
                "enabled": True,
            }
        ],
        fail_config_puts=True,
    )

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(recorder.handle)
        .with_runner_config_handler(recorder.handle)
        .build_client() as client
    ):
        chat = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "mcp-sync-failure-chat",
                "message": "Run without a confirmed MCP snapshot",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert chat.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert recorder.run_posts == []

        stream = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "mcp-sync-failure-stream",
                "message": "Stream without a confirmed MCP snapshot",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert stream.status_code == status.HTTP_200_OK
        final_payload = json.loads(stream.text.split("data:", maxsplit=1)[1].strip())
        assert final_payload["execution_status"] == "failed"
        assert final_payload["error_code"] == "cli_failed"
        assert recorder.stream_posts == []
        assert recorder.mcp_config[0]["server_id"] == "stale-runner-registration"


@pytest.mark.asyncio
async def test_ceo_empty_mcp_allowlist_sends_explicit_empty_mount_and_runner_snapshot() -> None:
    """CEO's automatic Runner MCP mount must remain empty when no allowlisted server exists."""
    async with IsolatedPostgresSchema() as pg_schema:
        database = ConsoleDatabase.from_settings(
            settings=(
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
        )
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                (
                    profile_hash,
                    mount_policy,
                    runner_sync_body,
                    mounted_server_ids,
                ) = await _resolve_ceo_mcp_mount(
                    session=session,
                    workspace_id="2d89ddca-c911-4263-bd0a-b3322ee6d9ef",
                    configured_cli_paths={},
                )
            assert profile_hash is None
            assert mounted_server_ids == ()
            assert mount_policy == {
                "server_ids": [],
                "require_read_only_mcp": False,
            }
            assert runner_sync_body is not None
            assert runner_sync_body["mcp_servers"] == []
        finally:
            await database.dispose()


def test_r2_mcp_runner_sync_and_chat_mount_enforce_identical_32_server_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep Chat mcp_mount_policy within Runner's 32-server PUT /v1/cli/config window."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.setenv("GATEWAY_CONSOLE_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    codex_bin = _write_executable(directory=tmp_path / "cli_bin", name="codex")
    recorder = _McpSyncRunnerRecorder()

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(recorder.handle)
        .with_runner_config_handler(recorder.handle)
        .build_client() as client
    ):
        assert (
            client.post(
                "/diagnostics/console/cli/path",
                json={"tool": "codex", "path": str(codex_bin)},
            ).status_code
            == status.HTTP_200_OK
        )
        for index in range(34):
            slug = f"srv-{index:02d}"
            put_resp = client.put(
                f"/diagnostics/console/mcp-registry/{slug}",
                json={
                    "serverId": slug,
                    "transport": "streamable_http",
                    "url": f"http://127.0.0.1:{8800 + index}/mcp",
                    "accessClass": "read_only",
                    "enabled": True,
                },
            )
            assert put_resp.status_code == status.HTTP_200_OK

        synced_servers = recorder.cli_config_puts[-1].get("mcp_servers")
        assert isinstance(synced_servers, list)
        expected_ids = [f"srv-{index:02d}" for index in range(32)]
        assert [item["server_id"] for item in synced_servers if isinstance(item, dict)] == (
            expected_ids
        )

        chat_resp = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-cap-window",
                "approval_mode": "workspace-write",
                "message": "Check bounded mount window",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert chat_resp.status_code == status.HTTP_200_OK
        assert recorder.run_posts[-1]["mcp_mount_policy"] == {
            "server_ids": expected_ids,
            "require_read_only_mcp": False,
        }


def test_r2_mcp_runner_reconciles_on_cli_read_probe_and_chat_dispatch_with_zero_db_sessions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconcile Runner PUT /v1/cli/config (with scope/workspace_ids) on CLI probe and before Chat runs."""

    async def _noop_schedule_tick(self: ConsoleScheduleRunner) -> None:
        _ = self

    monkeypatch.setattr(ConsoleScheduleRunner, "_run_tick", _noop_schedule_tick)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "operator.token").write_text("Bearer test-operator-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))
    monkeypatch.setenv("GATEWAY_CONSOLE_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    monkeypatch.delenv("HETERARCHY_EXCLUDED_BUILD_ROOT", raising=False)
    monkeypatch.delenv("HETERARCHY_RUST_BUILD_ROOT", raising=False)

    open_sessions = 0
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

    sky_mcp_bin = _write_executable(directory=tmp_path / "mcp_bin", name="sky-mcp")
    base_recorder = _McpSyncRunnerRecorder()
    runner_events: list[tuple[str, str, int, JsonObject]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        raw: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        body: JsonObject = raw if isinstance(raw, dict) else {}
        if request.url.path in (
            "/v1/cli/config",
            "/v1/cli/settings",
            "/v1/runs",
            "/v1/runs/stream",
        ):
            runner_events.append((request.method, request.url.path, open_sessions, body))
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
        if request.method == "PUT" and request.url.path == "/internal/v1/cli-config":
            return httpx.Response(status.HTTP_200_OK, json=body)
        return base_recorder.handle(request)

    ws_sky = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    ws_other = "33333333-3333-4333-8333-333333333333"
    expected_scope_wire: dict[str, tuple[str, list[str]]] = {
        "alexandria": ("global", []),
        "sky-backcraft": ("workspace", [ws_sky]),
        "sky-stdio": ("workspace", [ws_sky]),
    }

    def _assert_synced_scopes(payload: JsonObject) -> None:
        synced = payload.get("mcp_servers")
        assert isinstance(synced, list)
        observed = {
            str(entry["server_id"]): (entry["scope"], entry["workspace_ids"])
            for entry in synced
            if isinstance(entry, dict)
        }
        assert observed == expected_scope_wire

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=state_dir)
        .with_handler(handle)
        .with_runner_config_handler(handle)
        .build_client() as client
    ):
        for slug, body in (
            (
                "alexandria",
                {
                    "serverId": "alexandria",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8787/mcp",
                    "accessClass": "read_only",
                    "scope": "global",
                    "enabled": True,
                },
            ),
            (
                "sky-backcraft",
                {
                    "serverId": "sky-backcraft",
                    "transport": "streamable_http",
                    "url": "https://skybackcraft.store/mcp",
                    "accessClass": "read_only",
                    "scope": "workspace",
                    "workspaceIds": [ws_sky],
                    "enabled": True,
                },
            ),
            (
                "sky-stdio",
                {
                    "serverId": "sky-stdio",
                    "transport": "stdio",
                    "command": str(sky_mcp_bin),
                    "args": ["--serve"],
                    "accessClass": "read_only",
                    "scope": "workspace",
                    "workspaceIds": [ws_sky],
                    "enabled": True,
                },
            ),
        ):
            reg = client.put(f"/diagnostics/console/mcp-registry/{slug}", json=body)
            assert reg.status_code == status.HTTP_200_OK, reg.text

        # 1) After simulated Runner restart, GET /diagnostics/console/cli reconciles PUT /v1/cli/config.
        runner_events.clear()
        cli_probe = client.get("/diagnostics/console/cli")
        assert cli_probe.status_code == status.HTTP_200_OK
        assert [(method, path) for method, path, _sessions, _body in runner_events] == [
            ("PUT", "/v1/cli/config"),
            ("GET", "/v1/cli/settings"),
        ]
        _assert_synced_scopes(runner_events[0][3])

        # 2) Non-streaming Chat reconciles PUT /v1/cli/config with 0 open DB sessions before POST /v1/runs.
        runner_events.clear()
        sync_chat = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "reconcile-sync-chat",
                "workspace_id": ws_sky,
                "approval_mode": "read-only",
                "message": "List available MCP tools",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert sync_chat.status_code == status.HTTP_200_OK
        assert [(method, path, sessions) for method, path, sessions, _body in runner_events] == [
            ("PUT", "/v1/cli/config", 0),
            ("POST", "/v1/runs", 0),
        ]
        _assert_synced_scopes(runner_events[0][3])
        assert runner_events[1][3]["env_context"] == {"workspace_id": ws_sky}
        assert runner_events[1][3]["mcp_mount_policy"] == {
            "server_ids": ["alexandria", "sky-backcraft", "sky-stdio"],
            "require_read_only_mcp": True,
        }

        # 3) Streaming Chat reconciles PUT /v1/cli/config with 0 open DB sessions before POST /v1/runs/stream.
        runner_events.clear()
        stream_chat = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "reconcile-stream-chat",
                "workspace_id": ws_other,
                "approval_mode": "read-only",
                "message": "List available MCP tools in other workspace",
                "provider": "codex",
                "model_id": "gpt-6.2-sol",
                "effect": "high",
            },
        )
        assert stream_chat.status_code == status.HTTP_200_OK
        assert [(method, path, sessions) for method, path, sessions, _body in runner_events] == [
            ("PUT", "/v1/cli/config", 0),
            ("POST", "/v1/runs/stream", 0),
        ]
        _assert_synced_scopes(runner_events[0][3])
        assert runner_events[1][3]["env_context"] == {"workspace_id": ws_other}
        assert runner_events[1][3]["mcp_mount_policy"] == {
            "server_ids": ["alexandria"],
            "require_read_only_mcp": True,
        }

    assert open_sessions == 0


def test_r2_mcp_discovery_surfaces_and_prefers_local_zero_oauth_alexandria_wrapper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "home"
    local_wrapper = _write_executable(
        directory=fake_home / ".local" / "bin",
        name="heterarchy-alexandria-mcp",
    )
    monkeypatch.setenv("HOME", str(fake_home))

    def _runner_ok_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            return httpx.Response(200, json={}, request=request)
        return httpx.Response(404, json={"detail": "not found"}, request=request)

    with GatewayTestClientBuilder().with_handler(_runner_ok_handler).build_client() as client:
        standalone = client.get(
            "/diagnostics/console/mcp-registry",
            params={"includeDiscovered": "true"},
        )
        assert standalone.status_code == status.HTTP_200_OK, standalone.text
        standalone_by_id = {
            item["serverId"]: item for item in standalone.json()["discoveredCandidates"]
        }
        assert "heterarchy-alexandria" in standalone_by_id
        ha_item = standalone_by_id["heterarchy-alexandria"]
        assert ha_item["transport"] == "stdio"
        assert ha_item["command"] == str(local_wrapper.resolve())
        assert ha_item["args"] == []
        assert ha_item["url"] is None
        assert ha_item["suggestedAccessClass"] == "read_only"
        assert ha_item["suggestedScope"] == "global"
        assert ha_item["importable"] is True
        assert ha_item["alreadyRegistered"] is False

        codex_cfg = fake_home / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True, exist_ok=True)
        codex_cfg.write_text(
            "[mcp_servers.alexandria]\n"
            'url = "https://skyalxandria.store/mcp"\n'
            "[mcp_servers.local_helper]\n"
            'url = "http://127.0.0.1:8787/mcp"\n',
            encoding="utf-8",
        )
        overridden = client.get(
            "/diagnostics/console/mcp-registry",
            params={"includeDiscovered": "true"},
        )
        assert overridden.status_code == status.HTTP_200_OK, overridden.text
        by_id = {item["serverId"]: item for item in overridden.json()["discoveredCandidates"]}

        alexandria_item = by_id["alexandria"]
        assert alexandria_item["transport"] == "stdio"
        assert alexandria_item["command"] == str(local_wrapper.resolve())
        assert alexandria_item["url"] is None
        assert alexandria_item["suggestedAccessClass"] == "read_only"
        assert alexandria_item["suggestedScope"] == "global"
        assert alexandria_item["importable"] is True
        assert alexandria_item["unimportableReason"] is None

        local_helper = by_id["local_helper"]
        assert local_helper["transport"] == "streamable_http"
        assert local_helper["url"] == "http://127.0.0.1:8787/mcp"

        imported = client.put(
            "/diagnostics/console/mcp-registry/heterarchy-alexandria",
            json={
                "serverId": "heterarchy-alexandria",
                "displayName": ha_item["displayName"],
                "transport": ha_item["transport"],
                "command": ha_item["command"],
                "args": ha_item["args"],
                "accessClass": ha_item["suggestedAccessClass"],
                "scope": ha_item["suggestedScope"],
                "enabled": True,
            },
        )
        assert imported.status_code == status.HTTP_200_OK, imported.text
        imported_by_id = {item["serverId"]: item for item in imported.json()["servers"]}
        assert imported_by_id["heterarchy-alexandria"]["transport"] == "stdio"
        assert imported_by_id["heterarchy-alexandria"]["accessClass"] == "read_only"


@pytest.mark.asyncio
async def test_r2_runner_sync_and_dag_launch_exclude_gateway_admin_7979_mcp_urls() -> None:
    """Expose only Runner-effective MCPs and clear stale snapshots when the catalog empties."""
    for forbidden_url in (
        "http://127.0.0.1:7979/mcp",
        "http://[::ffff:127.0.0.1]:7979/mcp",
        "http://localhost.:7979/mcp/tools",
        "https://0.0.0.0:7979/mcp",
        "https://[::]:7979/mcp",
    ):
        assert is_forbidden_gateway_admin_mcp_url(url=forbidden_url) is True, forbidden_url
    for allowed_url in (
        "http://127.0.0.1:8787/mcp",
        "https://skybackcraft.store/mcp",
        "http://127.0.0.1:7979/health",
    ):
        assert is_forbidden_gateway_admin_mcp_url(url=allowed_url) is False, allowed_url

    workspace_id = UUID("2d89ddca-c911-4263-bd0a-b3322ee6d9ef")
    other_workspace_id = UUID("32180a44-6f49-4f8b-8bdd-d7f50d25f571")
    server_candidates: tuple[tuple[str, str, McpAccessClassEnum, list[str]], ...] = (
        (
            "gw-v4",
            "http://127.0.0.1:7979/mcp",
            McpAccessClassEnum.READ_ONLY,
            [],
        ),
        (
            "gw-v6-mapped",
            "http://[::ffff:127.0.0.1]:7979/mcp",
            McpAccessClassEnum.READ_ONLY,
            [],
        ),
        (
            "gw-localhost-dot",
            "http://localhost.:7979/mcp/tools",
            McpAccessClassEnum.READ_ONLY,
            [],
        ),
        (
            "local-rag",
            "http://127.0.0.1:8787/mcp",
            McpAccessClassEnum.READ_ONLY,
            [],
        ),
        (
            "sky-backcraft",
            "https://skybackcraft.store/mcp",
            McpAccessClassEnum.WRITE_CAPABLE,
            ["UPBIT_READ_TOKEN"],
        ),
    )
    candidates = [
        ConsoleMcpServerItem(
            serverId=server_id,
            displayName=server_id,
            transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
            command=None,
            args=[],
            url=url,
            envKeys=env_keys,
            pinnedTools=[],
            accessClass=access_class,
            scope=McpScopeEnum.GLOBAL,
            workspaceIds=[],
            enabled=True,
            description="",
            updatedAtMs=1700000000000,
        )
        for server_id, url, access_class, env_keys in server_candidates
    ]
    candidates.append(
        ConsoleMcpServerItem(
            serverId="workspace-only",
            displayName="Workspace-only MCP",
            transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
            command=None,
            args=[],
            url="https://workspace-mcp.example/mcp",
            envKeys=[],
            pinnedTools=[],
            accessClass=McpAccessClassEnum.READ_ONLY,
            scope=McpScopeEnum.WORKSPACE,
            workspaceIds=[str(workspace_id)],
            enabled=True,
            description="",
            updatedAtMs=1700000000000,
        )
    )
    payload = build_runner_mcp_servers_payload(servers=candidates)
    assert [entry["server_id"] for entry in payload] == [
        "local-rag",
        "sky-backcraft",
        "workspace-only",
    ]
    assert all("env" not in entry for entry in payload)

    async with IsolatedPostgresSchema() as schema:
        db = ConsoleDatabase.from_settings(
            settings=GatewaySettingsBuilder()
            .with_database_url(schema.database_url)
            .build_database()
        )
        try:
            await db.ensure_schema()
            async with db.create_session() as session:
                for item in candidates:
                    session.add(
                        ConsoleMcpServerORM(
                            server_id=item.server_id,
                            display_name=item.server_id,
                            transport=str(item.transport),
                            command=None,
                            args_json=[],
                            url=item.url,
                            env_keys_json=list(item.env_keys),
                            access_class=str(item.access_class),
                            scope=str(item.scope),
                            workspace_ids_json=list(item.workspace_ids),
                            enabled=True,
                            description="",
                            updated_at_ms=1700000000000,
                        )
                    )
                await session.commit()
            async with db.create_session() as read_session:
                registry = ConsoleMcpCatalogReadApplication(session=read_session)
                resolution = await registry.resolve_for_role(
                    request=ResolveMcpRoleMountRequest(
                        role=McpRoleScopeTargetEnum.WORKER,
                        workspaceId=workspace_id,
                        requestedServerIds=[item.server_id for item in candidates],
                    )
                )
                assert [item.server_id for item in resolution.mounted_servers] == [
                    "local-rag",
                    "sky-backcraft",
                    "workspace-only",
                ]
                assert resolution.excluded_server_ids == [
                    "gw-v4",
                    "gw-v6-mapped",
                    "gw-localhost-dot",
                ]

                chat_hash, chat_policy, chat_sync_body = await resolve_chat_runner_mcp_mount(
                    session=read_session,
                    workspace_id=str(workspace_id),
                    approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY,
                    configured_cli_paths={},
                )
                assert chat_hash is not None
                assert chat_policy is not None
                assert chat_policy["server_ids"] == ["local-rag", "workspace-only"]
                assert chat_sync_body is not None
                chat_synced = chat_sync_body["mcp_servers"]
                assert isinstance(chat_synced, list)
                assert [entry["server_id"] for entry in chat_synced if isinstance(entry, dict)] == [
                    "local-rag",
                    "sky-backcraft",
                    "workspace-only",
                ]

                other_chat_hash, other_chat_policy, _ = await resolve_chat_runner_mcp_mount(
                    session=read_session,
                    workspace_id=str(other_workspace_id),
                    approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY,
                    configured_cli_paths={},
                )
                assert other_chat_hash is not None
                assert other_chat_policy is not None
                assert other_chat_policy["server_ids"] == ["local-rag"]

                ctx = await resolve_workspace_dag_run_mcp_context(
                    session=read_session,
                    workspace_id=workspace_id,
                )
            assert [srv.server_id for srv in ctx.mcp_servers] == [
                "local-rag",
                "sky-backcraft",
                "workspace-only",
            ]
            assert ctx.runner_sync_body is not None
            raw_synced = ctx.runner_sync_body["mcp_servers"]
            assert isinstance(raw_synced, list)
            assert [entry["server_id"] for entry in raw_synced if isinstance(entry, dict)] == [
                "local-rag",
                "sky-backcraft",
                "workspace-only",
            ]

            async with db.create_session() as empty_session:
                await empty_session.execute(delete(ConsoleMcpServerORM))
                await empty_session.commit()
            async with db.create_session() as empty_session:
                empty_hash, empty_policy, empty_chat_sync = await resolve_chat_runner_mcp_mount(
                    session=empty_session,
                    workspace_id=None,
                    approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY,
                    configured_cli_paths={},
                )
                empty_dag_context = await resolve_workspace_dag_run_mcp_context(
                    session=empty_session,
                    workspace_id=workspace_id,
                )
            assert empty_hash is None
            assert empty_policy == {
                "server_ids": [],
                "require_read_only_mcp": True,
            }
            assert empty_chat_sync is not None
            assert empty_chat_sync["mcp_servers"] == []
            assert empty_dag_context.runner_sync_body is not None
            assert empty_dag_context.runner_sync_body["mcp_servers"] == []
        finally:
            await db.dispose()


def _make_mcp_server_orm(
    *,
    server_id: str,
    display_name: str,
    transport: McpRegistryTransportEnum,
    access_class: McpAccessClassEnum,
    scope: McpScopeEnum,
    pinned_tools: list[dict[str, str]],
    command: str | None = "/usr/bin/true",
    url: str | None = None,
    workspace_ids: list[str] | None = None,
) -> ConsoleMcpServerORM:
    return ConsoleMcpServerORM(
        server_id=server_id,
        display_name=display_name,
        transport=transport.value,
        command=command,
        args_json=[],
        url=url,
        env_keys_json=[],
        pinned_tools_json=pinned_tools,
        access_class=access_class.value,
        scope=scope.value,
        workspace_ids_json=workspace_ids or [],
        enabled=True,
        description="",
        updated_at_ms=1_000,
    )


@pytest.mark.asyncio
async def test_mcp_read_pin_mounting_canonical_workspace_ids_and_explicit_empty_launch(
    tmp_path: Path,
) -> None:
    """Verify bridged READ pins, project/workspace canonicalization, CEO room, and explicit []."""
    project_id = "365a0baf-af8a-41cb-b6db-b47e84bb1129"
    adopted_ws_id = "2d89ddca-c911-4263-bd0a-b3322ee6d9ef"
    schema_hash = "a" * 64
    async with IsolatedPostgresSchema() as pg_schema:
        db = ConsoleDatabase.from_settings(
            settings=(
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
        )
        try:
            await db.ensure_schema()
            async with db.create_session() as session:
                session.add(
                    ConsoleProjectORM(
                        project_id=project_id,
                        adopted_workspace_id=adopted_ws_id,
                        display_name="sky-backcraft",
                        host_path=str(tmp_path / "sky-backcraft"),
                        created_at_ms=1_000,
                        updated_at_ms=1_000,
                    )
                )
                session.add_all(
                    [
                        _make_mcp_server_orm(
                            server_id="local-ro",
                            display_name="Local RO",
                            transport=McpRegistryTransportEnum.STDIO,
                            access_class=McpAccessClassEnum.READ_ONLY,
                            scope=McpScopeEnum.GLOBAL,
                            pinned_tools=[
                                {
                                    "tool_name": "read_note",
                                    "input_schema_hash": schema_hash,
                                    "access": "READ",
                                }
                            ],
                        ),
                        _make_mcp_server_orm(
                            server_id="local-mixed",
                            display_name="Local Mixed",
                            transport=McpRegistryTransportEnum.STDIO,
                            access_class=McpAccessClassEnum.WRITE_CAPABLE,
                            scope=McpScopeEnum.WORKSPACE,
                            workspace_ids=[adopted_ws_id],
                            pinned_tools=[
                                {
                                    "tool_name": "lab_status",
                                    "input_schema_hash": schema_hash,
                                    "access": "READ",
                                },
                                {
                                    "tool_name": "collect_data",
                                    "input_schema_hash": "b" * 64,
                                    "access": "WRITE",
                                },
                            ],
                        ),
                        _make_mcp_server_orm(
                            server_id="local-unpinned-rw",
                            display_name="Unpinned RW",
                            transport=McpRegistryTransportEnum.STDIO,
                            access_class=McpAccessClassEnum.WRITE_CAPABLE,
                            scope=McpScopeEnum.GLOBAL,
                            pinned_tools=[],
                        ),
                        _make_mcp_server_orm(
                            server_id="remote-https-rw",
                            display_name="Remote HTTPS RW",
                            transport=McpRegistryTransportEnum.STREAMABLE_HTTP,
                            access_class=McpAccessClassEnum.WRITE_CAPABLE,
                            scope=McpScopeEnum.WORKSPACE,
                            command=None,
                            url="https://remote.example.com/mcp",
                            workspace_ids=[adopted_ws_id],
                            pinned_tools=[],
                        ),
                    ]
                )
                await session.commit()

            async with db.create_session() as read_session:
                app = ConsoleMcpCatalogReadApplication(session=read_session)
                via_project = await app.resolve_for_role(
                    request=ResolveMcpRoleMountRequest(
                        role="RESEARCHER",
                        workspaceId=UUID(project_id),
                    )
                )
                via_adopted = await app.resolve_for_role(
                    request=ResolveMcpRoleMountRequest(
                        role="RESEARCHER",
                        workspaceId=UUID(adopted_ws_id),
                    )
                )
                assert [s.server_id for s in via_project.mounted_servers] == [
                    "local-mixed",
                    "local-ro",
                ]
                assert [s.server_id for s in via_adopted.mounted_servers] == [
                    "local-mixed",
                    "local-ro",
                ]
                _, ceo_policy, _, ceo_server_ids = await _resolve_ceo_mcp_mount(
                    session=read_session,
                    workspace_id=project_id,
                    configured_cli_paths={},
                )
                assert ceo_policy is not None
                assert ceo_policy["server_ids"] == [
                    "local-mixed",
                    "local-ro",
                    "local-unpinned-rw",
                    "remote-https-rw",
                ]
                assert ceo_server_ids == (
                    "local-mixed",
                    "local-ro",
                    "local-unpinned-rw",
                    "remote-https-rw",
                )
                assert ceo_policy["require_read_only_mcp"] is False

                chat_hash, chat_policy, _ = await resolve_chat_runner_mcp_mount(
                    session=read_session,
                    workspace_id=project_id,
                    approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY,
                    configured_cli_paths={},
                )
                assert chat_hash is not None
                assert chat_policy is not None
                assert chat_policy["server_ids"] == ["local-mixed", "local-ro"]

                dag_ctx = await resolve_workspace_dag_run_mcp_context(
                    session=read_session,
                    workspace_id=UUID(project_id),
                )
                by_id = {srv.server_id: srv for srv in dag_ctx.mcp_servers}
                assert by_id["local-mixed"].has_read_pin is True
                assert by_id["local-ro"].has_read_pin is True
                assert by_id["local-unpinned-rw"].has_read_pin is False
                assert by_id["remote-https-rw"].has_read_pin is False
        finally:
            await db.dispose()


def test_mcp_sync_pins_auto_populates_and_preserves_existing_read_overrides() -> None:
    """sync-pins persists READ-only for read_only servers and preserves READ overrides on WC."""
    initial_hash = "1" * 64
    updated_hash = "2" * 64
    write_hash = "3" * 64

    def _runner_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            raw = json.loads(request.content.decode("utf-8"))
            return httpx.Response(status_code=200, json=raw)
        if request.method == "POST" and request.url.path == "/v1/mcp/servers/mixed-cli/probe":
            return httpx.Response(
                status_code=200,
                json={
                    "server_id": "mixed-cli",
                    "transport": "stdio",
                    "access_class": "write_capable",
                    "healthy": True,
                    "initialized": True,
                    "tools_count": 2,
                    "tool_names": ["lab_status", "collect_data"],
                    "tool_schemas": [
                        {
                            "tool_name": "lab_status",
                            "input_schema_hash": updated_hash,
                            "suggested_access": "READ",
                        },
                        {
                            "tool_name": "collect_data",
                            "input_schema_hash": write_hash,
                            "suggested_access": "WRITE",
                        },
                    ],
                },
            )
        if request.method == "POST" and request.url.path == "/v1/mcp/servers/ro-cli/probe":
            return httpx.Response(
                status_code=200,
                json={
                    "server_id": "ro-cli",
                    "transport": "stdio",
                    "access_class": "read_only",
                    "healthy": True,
                    "initialized": True,
                    "tools_count": 2,
                    "tool_names": ["read_note", "write_note"],
                    "tool_schemas": [
                        {
                            "tool_name": "read_note",
                            "input_schema_hash": initial_hash,
                            "suggested_access": "READ",
                        },
                        {
                            "tool_name": "write_note",
                            "input_schema_hash": write_hash,
                            "suggested_access": "WRITE",
                        },
                    ],
                },
            )
        return httpx.Response(status_code=404, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(_runner_handler).build_client() as client:
        # read_only server auto-pins only READ tools on upsert.
        ro_resp = client.put(
            "/diagnostics/console/mcp-registry/ro-cli",
            json={
                "serverId": "ro-cli",
                "displayName": "RO CLI",
                "transport": "stdio",
                "command": "/usr/bin/true",
                "args": [],
                "accessClass": "read_only",
                "scope": "global",
                "workspaceIds": [],
                "enabled": True,
            },
        )
        assert ro_resp.status_code == status.HTTP_200_OK
        ro_item = next(s for s in ro_resp.json()["servers"] if s["serverId"] == "ro-cli")
        assert ro_item["pinnedTools"] == [
            {"toolName": "read_note", "inputSchemaHash": initial_hash, "access": "READ"}
        ]

        # write_capable server defaults new tools to WRITE, then sync-pins preserves prior READ.
        wc_resp = client.put(
            "/diagnostics/console/mcp-registry/mixed-cli",
            json={
                "serverId": "mixed-cli",
                "displayName": "Mixed CLI",
                "transport": "stdio",
                "command": "/usr/bin/true",
                "args": [],
                "accessClass": "write_capable",
                "scope": "global",
                "workspaceIds": [],
                "enabled": True,
                "pinnedTools": [
                    {
                        "toolName": "lab_status",
                        "inputSchemaHash": initial_hash,
                        "access": "READ",
                    }
                ],
            },
        )
        assert wc_resp.status_code == status.HTTP_200_OK
        sync_resp = client.post("/diagnostics/console/mcp-registry/mixed-cli/sync-pins")
        assert sync_resp.status_code == status.HTTP_200_OK
        mixed_item = next(s for s in sync_resp.json()["servers"] if s["serverId"] == "mixed-cli")
        assert mixed_item["pinnedTools"] == [
            {"toolName": "lab_status", "inputSchemaHash": updated_hash, "access": "READ"},
            {"toolName": "collect_data", "inputSchemaHash": write_hash, "access": "WRITE"},
        ]
