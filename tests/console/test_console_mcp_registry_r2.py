"""Contract tests for R2 unified MCP catalog and mechanical role-scope filtering."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import status

from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def test_r2_mcp_registry_validation_secret_redaction_and_role_scope_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce transport/secret validation and block write_capable MCPs on read-only DAG roles."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    with GatewayTestClientBuilder().build_client() as client:
        # 1. Secret smuggling via '=' in envKeys fails closed with 422.
        secret_leak = client.put(
            "/diagnostics/console/mcp-registry/alexandria",
            json={
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "https://127.0.0.1:8787/mcp",
                "envKeys": ["ALEXANDRIA_TOKEN=super-secret-value"],
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert secret_leak.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 2. Invalid transport mixes (stdio with url, streamable_http with command) fail 422.
        bad_stdio = client.put(
            "/diagnostics/console/mcp-registry/bad-stdio",
            json={
                "serverId": "bad-stdio",
                "transport": "stdio",
                "url": "https://127.0.0.1:8000/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert bad_stdio.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        bad_http = client.put(
            "/diagnostics/console/mcp-registry/bad-http",
            json={
                "serverId": "bad-http",
                "transport": "streamable_http",
                "command": "npx",
                "url": "https://127.0.0.1:8000/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert bad_http.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 3. Register read_only + write_capable + disabled servers cleanly.
        reg_ro = client.put(
            "/diagnostics/console/mcp-registry/alexandria",
            json={
                "serverId": "alexandria",
                "displayName": "Alexandria Knowledge Base",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "envKeys": ["ALEXANDRIA_TOKEN"],
                "accessClass": "read_only",
                "enabled": True,
                "description": "Read-only project memory search.",
            },
        )
        assert reg_ro.status_code == status.HTTP_200_OK, reg_ro.text

        reg_rw = client.put(
            "/diagnostics/console/mcp-registry/github-write",
            json={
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
        )
        assert reg_rw.status_code == status.HTTP_200_OK, reg_rw.text

        reg_disabled = client.put(
            "/diagnostics/console/mcp-registry/disabled-ro",
            json={
                "serverId": "disabled-ro",
                "transport": "stdio",
                "command": "uvx",
                "args": ["mcp-disabled"],
                "accessClass": "read_only",
                "enabled": False,
            },
        )
        assert reg_disabled.status_code == status.HTTP_200_OK

        # 4. Path vs payload serverId mismatch returns 400.
        mismatch = client.put(
            "/diagnostics/console/mcp-registry/other-id",
            json={
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert mismatch.status_code == status.HTTP_400_BAD_REQUEST

        listing = client.get("/diagnostics/console/mcp-registry")
        assert listing.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in listing.json()["servers"]] == [
            "alexandria",
            "disabled-ro",
            "github-write",
        ]

        # 5. Mechanical filtering: read-only roles NEVER receive write_capable or disabled MCPs.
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

            # Explicit request of write_capable on read-only role MUST fail closed with 403.
            explicit_forbidden = client.post(
                "/diagnostics/console/mcp-registry/resolve-role-mount",
                json={"role": ro_role, "requestedServerIds": ["alexandria", "github-write"]},
            )
            assert explicit_forbidden.status_code == status.HTTP_403_FORBIDDEN, ro_role
            assert explicit_forbidden.json()["code"] == "MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE"

        # 6. Worker & chat can mount enabled write_capable + read_only MCPs cleanly.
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

        # 7. Delete removes entry cleanly and updates listing.
        deleted = client.delete("/diagnostics/console/mcp-registry/disabled-ro")
        assert deleted.status_code == status.HTTP_200_OK
        assert [s["serverId"] for s in deleted.json()["servers"]] == [
            "alexandria",
            "github-write",
        ]


def test_r2_mcp_registry_rejects_malformed_ids_url_secrets_non_loopback_http_and_protected_env_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject malformed slugs cleanly (400/422) and mirror Runner URL, arg, and envKey fail-closed checks."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    with GatewayTestClientBuilder().build_client() as client:
        # 1. Malformed server_id on PUT / DELETE / resolve-role-mount never escapes as HTTP 500.
        bad_put_id = client.put(
            "/diagnostics/console/mcp-registry/BAD_UPPER",
            json={
                "serverId": "alexandria",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert bad_put_id.status_code == status.HTTP_400_BAD_REQUEST

        bad_del_id = client.delete("/diagnostics/console/mcp-registry/INVALID%20ID!")
        assert bad_del_id.status_code == status.HTTP_400_BAD_REQUEST

        bad_mount_ids = client.post(
            "/diagnostics/console/mcp-registry/resolve-role-mount",
            json={"role": "WORKER", "requestedServerIds": ["BAD UPPER!"]},
        )
        assert bad_mount_ids.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 2. Embedded credentials, quotes, and non-loopback plaintext http:// fail closed 422.
        for rejected_url in (
            "https://user:supersecret@mcp.example.com/mcp",
            "http://mcp.example.com/mcp",
            "https://mcp.example.com/mcp?q='quote'",
            "HTTP://127.0.0.1:8787/mcp",
        ):
            bad_url_resp = client.put(
                "/diagnostics/console/mcp-registry/bad-url",
                json={
                    "serverId": "bad-url",
                    "transport": "streamable_http",
                    "url": rejected_url,
                    "accessClass": "read_only",
                    "enabled": True,
                },
            )
            assert bad_url_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                rejected_url,
                bad_url_resp.text,
            )

        # Loopback http:// (localhost / ::1) and remote https:// remain permitted.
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

        # 3. Oversized stdio args (> MAX_ARG_CHARS=512) fail closed 422.
        oversized_arg = client.put(
            "/diagnostics/console/mcp-registry/oversized-arg",
            json={
                "serverId": "oversized-arg",
                "transport": "stdio",
                "command": "uvx",
                "args": ["x" * 513],
                "accessClass": "read_only",
                "enabled": True,
            },
        )
        assert oversized_arg.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 4. Protected envKeys and lowercase envKeys fail closed 422 matching Runner.
        for rejected_env_key in (
            "LD_PRELOAD",
            "DYLD_INSERT_LIBRARIES",
            "PATH",
            "TMPDIR",
            "alexandria_token",
        ):
            bad_env = client.put(
                "/diagnostics/console/mcp-registry/bad-env",
                json={
                    "serverId": "bad-env",
                    "transport": "stdio",
                    "command": "uvx",
                    "args": ["mcp-tool"],
                    "envKeys": [rejected_env_key],
                    "accessClass": "read_only",
                    "enabled": True,
                },
            )
            assert bad_env.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                rejected_env_key,
                bad_env.text,
            )
