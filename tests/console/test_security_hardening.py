"""Security hardening regression tests covering ingress, path confinement, MCP, OAuth, broker, and RESP2."""

import asyncio
import hashlib
import os
import stat
import tomllib
from pathlib import Path
from typing import Never
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi import status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.oauth_mcp.console_mcp_tools_app import call_mcp_tool
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.utils.chat_context_utils import (
    resolve_attached_skill_instructions,
    resolve_chat_working_directory,
)
from app.console.utils.oauth_http_utils import resolve_rate_limit_subject
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    OAuthRateLimitBudgetEnum,
    OAuthRedisKeyEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.redis.resp_wire import (
    MAX_RESP_ARRAY_LEN,
    MAX_RESP_BULK_BYTES,
    MAX_RESP_DEPTH,
    RedisRespError,
    read_resp_frame,
)
from tests.shared.discussion_test_builder import pkce_pair
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder


@pytest.mark.asyncio
async def test_public_ingress_blocks_forwarded_non_loopback_and_fallback_token_injection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block remote/forwarded access to non-public routes and never inject local fallback tokens."""
    token_dir = tmp_path / "gateway-auth"
    token_dir.mkdir(mode=0o700)
    (token_dir / "operator.token").write_text("Bearer secret-operator-token\n", encoding="utf-8")
    (token_dir / "forge-api.token").write_text("Bearer secret-forge-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))

    observed_upstream: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed_upstream.append(
            (request.method, request.url.path, request.headers.get("authorization"))
        )
        return httpx.Response(status.HTTP_200_OK, json={"ok": True})

    app = (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=token_dir)
        .with_handler(handler)
        .build_app()
    )
    sample_ws = str(uuid4())
    local_only_probes: tuple[tuple[str, str], ...] = (
        ("GET", "/diagnostics/daemon-logs"),
        ("GET", "/diagnostics/console/mcp-connections"),
        ("GET", "/diagnostics/console/broker"),
        ("GET", "/diagnostics/console/projects"),
        ("GET", f"/orchestrations/workspaces/{sample_ws}/teams"),
        ("GET", "/diagnostics/console/notifications"),
        ("GET", "/diagnostics/console/oauth-mcp-status"),
        ("GET", "/diagnostics/console/model-catalog"),
        ("GET", "/diagnostics/console/discussions"),
        ("POST", f"/diagnostics/console/workspaces/{sample_ws}/dag-runs/launch"),
        ("POST", "/diagnostics/console/media"),
        ("POST", "/forges/locations/list"),
        ("GET", "/orchestrations/profiles"),
    )

    async with app.router.lifespan_context(app):
        # Drop the startup settings push; only request-driven upstream traffic is asserted below.
        observed_upstream.clear()

        # 1. Forwarded headers from a loopback reverse proxy must be rejected on every local route.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 52000)),
            base_url="http://127.0.0.1:7979",
        ) as proxied_client:
            for proxy_header in (
                {"X-Forwarded-For": "203.0.113.50"},
                {"CF-Connecting-IP": "203.0.113.50"},
                {"Forwarded": "for=203.0.113.50;proto=https"},
                {"Host": "testserver"},
            ):
                for method, path in local_only_probes:
                    resp = await proxied_client.request(method, path, headers=proxy_header)
                    assert resp.status_code == status.HTTP_403_FORBIDDEN, (
                        method,
                        path,
                        proxy_header,
                    )

            # Public health & discovery routes remain accessible over forwarded ingress.
            assert (
                await proxied_client.get(
                    "/health/live", headers={"X-Forwarded-For": "203.0.113.50"}
                )
            ).status_code == status.HTTP_200_OK
            assert (
                await proxied_client.get(
                    "/.well-known/oauth-protected-resource/mcp",
                    headers={
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "gw.example.com",
                    },
                )
            ).status_code == status.HTTP_200_OK

        # 2. Direct non-loopback peer (no proxy headers) must be rejected on local routes and
        # must require OAuth on POST /mcp (M1).
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 44321)),
            base_url="http://127.0.0.1:7979",
        ) as remote_client:
            for method, path in local_only_probes:
                resp = await remote_client.request(method, path)
                assert resp.status_code == status.HTTP_403_FORBIDDEN, (method, path)

            mcp_denied = await remote_client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert mcp_denied.status_code == status.HTTP_401_UNAUTHORIZED

    assert observed_upstream == []


def test_workspace_confinement_blocks_sensitive_dirs_root_and_chat_skill_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject '/', sensitive credential/system dirs, excluded build roots, and symlinked skills."""
    fake_home = tmp_path / "home"
    ssh_dir = fake_home / ".ssh"
    heterarchy_dir = fake_home / ".heterarchy" / "runtime"
    excluded_dir = tmp_path / "ExternalSSD" / "RustBuild"
    ssh_dir.mkdir(parents=True)
    heterarchy_dir.mkdir(parents=True)
    excluded_dir.mkdir(parents=True)
    (ssh_dir / "id_ed25519").write_text("private-key-placeholder\n", encoding="utf-8")
    (heterarchy_dir / "operator.token").write_text("Bearer secret\n", encoding="utf-8")
    (excluded_dir / "artifact.txt").write_text("build-output\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))

    with (
        GatewayTestClientBuilder()
        .with_excluded_build_root(str(excluded_dir))
        .build_client() as client
    ):
        for forbidden_dir, target_file in (
            ("/", "etc/hosts"),
            ("/etc", "hosts"),
            (str(ssh_dir), "id_ed25519"),
            (str(heterarchy_dir), "operator.token"),
            (str(excluded_dir), "artifact.txt"),
        ):
            snippet = client.post(
                "/diagnostics/console/discussion/source-snippet",
                json={
                    "workspacePath": forbidden_dir,
                    "relativePath": target_file,
                    "endLine": None,
                    "startLine": None,
                },
            )
            assert snippet.status_code == status.HTTP_400_BAD_REQUEST, forbidden_dir

            verify = client.post(
                "/diagnostics/console/discussion/verify-citations",
                json={"workspacePath": forbidden_dir, "targets": [target_file]},
            )
            assert verify.status_code == status.HTTP_400_BAD_REQUEST, forbidden_dir

        # Project registration rejects '..' traversal segments and forbidden roots on ensure-scope.
        traversal_proj = client.post(
            "/diagnostics/console/projects",
            json={"display_name": "Bad", "host_path": f"{tmp_path}/../etc"},
        )
        assert traversal_proj.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        root_proj_id = str(uuid4())
        created = client.post(
            "/diagnostics/console/projects",
            json={"project_id": root_proj_id, "display_name": "Root", "host_path": "/"},
        )
        assert created.status_code == status.HTTP_200_OK
        ensured = client.post(f"/diagnostics/console/projects/{root_proj_id}/ensure-scope")
        assert ensured.status_code == status.HTTP_400_BAD_REQUEST

    # Chat working directory rejects forbidden directories.
    with pytest.raises(Exception, match="forbidden"):
        resolve_chat_working_directory(workspace_path=str(ssh_dir))
    with pytest.raises(Exception, match="forbidden"):
        resolve_chat_working_directory(workspace_path="/")

    # Chat global skill loading refuses symlinked SKILL.md targets (L2).
    codex_skills = fake_home / ".codex" / "skills" / "linked-skill"
    codex_skills.mkdir(parents=True)
    outside_secret = tmp_path / "outside.md"
    outside_secret.write_text("---\nname: linked-skill\n---\nSECRET BODY\n", encoding="utf-8")
    (codex_skills / "SKILL.md").symlink_to(outside_secret)
    loaded, unresolved = resolve_attached_skill_instructions(
        raw_skills=("linked-skill",), workspace_root=None
    )
    assert loaded == []
    assert unresolved == ["linked-skill"]


def test_mcp_connections_escapes_toml_rejects_control_chars_and_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent TOML injection, control-char smuggling, and symlink overwrites on MCP upsert."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    with GatewayTestClientBuilder().build_client() as client:
        # Control chars (\n / \r / \x00) rejected with 422.
        injected = client.post(
            "/diagnostics/console/mcp-connections",
            json={
                "id": "evil",
                "name": "Evil",
                "description": "Inject",
                "transport": "url",
                "endpoint": 'https://ok.example"\n[mcp_servers.pwn]\ncommand = "/bin/sh',
                "auth_kind": "None",
                "target": "codex",
            },
        )
        assert injected.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # Quotes and backslashes without newlines must be safely escaped into valid TOML.
        quoted = client.post(
            "/diagnostics/console/mcp-connections",
            json={
                "id": "quoted-srv",
                "name": "Quoted",
                "description": "Safe quoting test",
                "transport": "url",
                "endpoint": 'https://mcp.example.com/?q="a\\b"',
                "auth_kind": "None",
                "target": "both",
            },
        )
        assert quoted.status_code == status.HTTP_200_OK
        codex_cfg = fake_home / ".codex" / "config.toml"
        parsed = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
        assert parsed["mcp_servers"]["quoted-srv"]["url"] == 'https://mcp.example.com/?q="a\\b"'
        assert stat.S_IMODE(codex_cfg.stat().st_mode) == 0o600

        # Symlink target for ~/.gemini/antigravity/mcp_config.json is rejected fail-closed.
        agy_cfg = fake_home / ".gemini" / "antigravity" / "mcp_config.json"
        agy_cfg.unlink()
        victim_file = tmp_path / "victim.json"
        victim_file.write_text("original", encoding="utf-8")
        agy_cfg.symlink_to(victim_file)
        symlink_resp = client.post(
            "/diagnostics/console/mcp-connections",
            json={
                "id": "sym-srv",
                "name": "Sym",
                "description": "Symlink test",
                "transport": "url",
                "endpoint": "https://mcp.example.com",
                "auth_kind": "None",
                "target": "antigravity",
            },
        )
        assert symlink_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert victim_file.read_text(encoding="utf-8") == "original"


@pytest.mark.asyncio
async def test_oauth_hardening_escalation_open_redirect_binding_rate_limit_and_tool_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify OAuth operator isolation, redirect validation, strict binding, XFF, and tool redaction."""
    token_dir = tmp_path / "auth"
    token_dir.mkdir(mode=0o700)
    (token_dir / "operator.token").write_text("Bearer real-operator-secret\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))

    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_local_auth_fallback_dir(path=token_dir)
        .build_client()
    ) as client:
        # 1. Invalid / unsafe redirect URIs rejected at registration.
        for bad_uri in (
            "javascript:alert(1)",
            "data:text/html,hi",
            "http://evil.example/cb",
            "https://valid.example/cb#frag",
            "https://user:pass@valid.example/cb",
        ):
            reg_bad = client.post(
                "/oauth/register",
                json={"client_name": "BadRedirect", "redirect_uris": [bad_uri]},
            )
            assert reg_bad.status_code == status.HTTP_400_BAD_REQUEST, bad_uri

        # 2. Public (secretless) DCR cannot request client_credentials.
        bad_cc_dcr = client.post(
            "/oauth/register",
            json={
                "client_name": "PublicCC",
                "grant_types": ["client_credentials"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert bad_cc_dcr.status_code == status.HTTP_400_BAD_REQUEST

        # 3. Registered client with empty redirect_uris must NOT act as an open redirect.
        empty_redirect_client = client.post(
            "/oauth/register",
            json={"client_name": "EmptyRedirect"},
        )
        assert empty_redirect_client.status_code == status.HTTP_201_CREATED
        empty_cid = empty_redirect_client.json()["client_id"]
        open_redirect = client.get(
            "/oauth/authorize",
            params={"client_id": empty_cid, "redirect_uri": "https://attacker.example/steal"},
            follow_redirects=False,
        )
        assert open_redirect.status_code == status.HTTP_400_BAD_REQUEST

        # Public client also cannot invoke client_credentials grant on /oauth/token.
        public_cc = client.post(
            "/oauth/token",
            data={"grant_type": "client_credentials", "client_id": empty_cid},
        )
        assert public_cc.status_code == status.HTTP_401_UNAUTHORIZED

        # 4. Remote/proxied /oauth/authorize without redirect_uri is rejected.
        remote_no_redir = client.get(
            "/oauth/authorize",
            headers={"X-Forwarded-For": "203.0.113.55"},
        )
        assert remote_no_redir.status_code == status.HTTP_400_BAD_REQUEST

        # 5. Confidential client binding cannot be bypassed by omitting client_id/redirect_uri.
        conf_redirect = "https://client.example.com/callback"
        conf_reg = client.post(
            "/oauth/register",
            json={
                "client_name": "ConfidentialClient",
                "redirect_uris": [conf_redirect],
                "grant_types": ["authorization_code", "refresh_token", "client_credentials"],
                "token_endpoint_auth_method": "client_secret_post",
            },
        ).json()
        verifier, challenge = pkce_pair(
            verifier="security-regression-pkce-verifier-0123456789-abcdefghij"
        )
        auth_resp = client.get(
            "/oauth/authorize",
            params={
                "client_id": conf_reg["client_id"],
                "redirect_uri": conf_redirect,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        assert auth_resp.status_code == status.HTTP_302_FOUND
        code = parse_qs(urlsplit(auth_resp.headers["location"]).query)["code"][0]

        # Omitting client_id / client_secret must fail with 401 invalid_client.
        omit_client = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": conf_redirect,
                "code_verifier": verifier,
            },
        )
        assert omit_client.status_code == status.HTTP_401_UNAUTHORIZED
        assert omit_client.json()["error"] == "invalid_client"

        # Mint a real confidential token (with refresh) and verify refresh requires client auth.
        auth_resp2 = client.get(
            "/oauth/authorize",
            params={
                "client_id": conf_reg["client_id"],
                "redirect_uri": conf_redirect,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        code2 = parse_qs(urlsplit(auth_resp2.headers["location"]).query)["code"][0]
        tok_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "redirect_uri": conf_redirect,
                "client_id": conf_reg["client_id"],
                "client_secret": conf_reg["client_secret"],
                "code_verifier": verifier,
            },
        )
        assert tok_resp.status_code == status.HTTP_200_OK
        access_token = tok_resp.json()["access_token"]
        refresh_token = tok_resp.json()["refresh_token"]

        # Confidential refresh without client_id/secret fails with 401 (does NOT revoke token).
        bad_refresh = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        )
        assert bad_refresh.status_code == status.HTTP_401_UNAUTHORIZED

        # 6. OAuth MCP access token MUST NOT authorize operator scope-intents endpoint (C4).
        escalated = client.get(
            "/diagnostics/console/projects/scope-intents",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert escalated.status_code == status.HTTP_401_UNAUTHORIZED

        # Real operator.token still works.
        legit_op = client.get(
            "/diagnostics/console/projects/scope-intents",
            headers={"Authorization": "Bearer real-operator-secret"},
        )
        assert legit_op.status_code == status.HTTP_200_OK

        # 7. Malicious X-Forwarded-Host/Proto with quotes is not reflected into WWW-Authenticate.
        bad_host_mcp = client.post(
            "/mcp",
            headers={
                "x-forwarded-proto": "javascript",
                "x-forwarded-host": 'evil.com", realm="pwned',
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert bad_host_mcp.status_code == status.HTTP_401_UNAUTHORIZED
        assert "javascript" not in bad_host_mcp.headers["www-authenticate"]
        assert "pwned" not in bad_host_mcp.headers["www-authenticate"]

    # 8. Rate-limit subject takes rightmost XFF from loopback proxy and ignores XFF from remote peer.
    from starlette.requests import Request as StarletteRequest

    loopback_req = StarletteRequest(
        scope={
            "type": "http",
            "method": "POST",
            "path": "/oauth/token",
            "headers": [(b"x-forwarded-for", b"1.1.1.1, 203.0.113.77")],
            "client": ("127.0.0.1", 51000),
            "scheme": "http",
            "server": ("127.0.0.1", 7979),
        }
    )
    direct_remote_req = StarletteRequest(
        scope={
            "type": "http",
            "method": "POST",
            "path": "/oauth/token",
            "headers": [(b"x-forwarded-for", b"1.1.1.1")],
            "client": ("198.51.100.8", 44321),
            "scheme": "http",
            "server": ("127.0.0.1", 7979),
        }
    )
    digest_len = int(OAuthRateLimitBudgetEnum.SUBJECT_DIGEST_HEX_LENGTH)
    expected_rightmost = f"ip:{hashlib.sha256(b'203.0.113.77').hexdigest()[:digest_len]}"
    expected_direct = f"ip:{hashlib.sha256(b'198.51.100.8').hexdigest()[:digest_len]}"
    assert (
        resolve_rate_limit_subject(request=loopback_req, prefer_bearer_subject=False)
        == expected_rightmost
    )
    assert (
        resolve_rate_limit_subject(request=direct_remote_req, prefer_bearer_subject=False)
        == expected_direct
    )
    assert OAuthRedisKeyEnum.RATE_LIMIT_AUTHORIZE_PREFIX.value == "oauth:authorize:"

    # 9. MCP tool errors never leak raw internal exception messages (M3).
    async def _exploding_read(*, session: AsyncSession) -> Never:
        _ = session
        raise RuntimeError("secret-pg-password-leak-internal-sql")

    monkeypatch.setattr(
        "app.console.application.oauth_mcp.console_mcp_tools_app.load_skill_packages",
        _exploding_read,
    )

    async with httpx.AsyncClient() as http_client, AsyncSession() as db_session:
        calling = OrchestrationCalling(
            client=http_client,
            base_url="http://127.0.0.1:8798",
            authorization=None,
            trace=None,
            session_id=None,
        )
        forge_calling = ForgeCalling(
            client=http_client,
            base_url="http://127.0.0.1:8797/api/v1",
            authorization=None,
            trace=None,
        )
        runner_calling = RunnerCalling(client=http_client, base_url="http://127.0.0.1:8800")
        runtime_settings = GatewaySettingsBuilder().build_runtime()
        database = ConsoleDatabase.from_settings(settings=GatewaySettingsBuilder().build_database())
        lock_registry = KeyedProjectLockRegistry()
        schedule_runner = ConsoleScheduleRunner(
            database=database,
            runtime_settings=runtime_settings,
            runner_calling=runner_calling,
            lock_registry=lock_registry,
            forge_caller_factory=lambda: forge_calling,
            orchestration_caller_factory=lambda: calling,
        )
        redis_pool = RedisConnectionPool(
            redis_url="redis://127.0.0.1:1/0",
            key_prefix="test:sec:",
            max_size=4,
            connect_timeout_seconds=1.0,
            command_timeout_seconds=1.0,
        )
        cache_store = RedisCacheStore(pool=redis_pool)
        try:
            tool_result = await call_mcp_tool(
                name="heterarchy_list_skill_packages",
                arguments={},
                session=db_session,
                orchestration_calling=calling,
                forge_calling=forge_calling,
                schedule_runner=schedule_runner,
                database=database,
                lock_registry=lock_registry,
                cache_store=cache_store,
                broker_probe_loopback_host=None,
            )
        finally:
            await redis_pool.aclose()
            await database.dispose()
        assert tool_result.is_error is True
        assert "secret-pg-password-leak" not in tool_result.content[0].text
        assert tool_result.content[0].text == (
            "heterarchy_list_skill_packages failed due to an internal error"
        )


def test_broker_ssrf_and_public_domain_private_ip_rejection() -> None:
    """Reject cloud-metadata/link-local/unspecified broker targets and non-global public_domain IPs."""
    with GatewayTestClientBuilder().build_client() as client:
        for forbidden_addr in (
            "169.254.169.254:80",
            "0.0.0.0:8811",
            "[fe80::1]:8811",
            "metadata.google.internal:80",
        ):
            resp = client.post(
                "/diagnostics/console/broker",
                json={
                    "mode": "single_node",
                    "broker_address": forbidden_addr,
                    "quorum_size": 1,
                    "fencing_epoch": 1,
                    "operations_address": "127.0.0.1:9811",
                },
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, forbidden_addr

        for private_domain in (
            "https://10.0.0.1",
            "https://192.168.1.5:8443",
            "https://169.254.169.254",
            "https://[fd00::1]",
        ):
            resp = client.put(
                "/diagnostics/console/runtime-settings",
                headers={"host": "127.0.0.1:7979"},
                json={"public_domain": private_domain, "excluded_build_root": None},
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, private_domain


@pytest.mark.asyncio
async def test_resp_wire_enforces_frame_size_array_depth_and_crlf_bounds() -> None:
    """Fail closed with RedisRespError on oversized bulk, array, depth, or malformed RESP frames."""

    def _reader_with(payload: bytes) -> asyncio.StreamReader:
        reader = asyncio.StreamReader()
        reader.feed_data(payload)
        reader.feed_eof()
        return reader

    with pytest.raises(RedisRespError, match="bulk string length"):
        await read_resp_frame(
            reader=_reader_with(f"${MAX_RESP_BULK_BYTES + 1}\r\n".encode("ascii"))
        )

    with pytest.raises(RedisRespError, match="terminator"):
        await read_resp_frame(reader=_reader_with(b"$3\r\nabcXX"))

    with pytest.raises(RedisRespError, match="array length"):
        await read_resp_frame(reader=_reader_with(f"*{MAX_RESP_ARRAY_LEN + 1}\r\n".encode("ascii")))

    nested = b"*1\r\n" * (MAX_RESP_DEPTH + 2) + b":1\r\n"
    with pytest.raises(RedisRespError, match="nesting depth"):
        await read_resp_frame(reader=_reader_with(nested))

    with pytest.raises(RedisRespError, match="Invalid RESP"):
        await read_resp_frame(reader=_reader_with(b"$notanint\r\n"))

    # Confirm valid bounded frame still decodes cleanly.
    valid = await read_resp_frame(reader=_reader_with(b"*2\r\n$2\r\nOK\r\n:42\r\n"))
    assert valid == ["OK", 42]
    assert os.name != ""


def test_local_auth_fallback_dir_is_frozen_at_startup_and_rejects_relative_or_symlink_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject relative/blank paths at startup, reject symlink dirs, and ignore runtime env mutation."""
    bad_nul_path = f"{tmp_path}/bad\x00path"
    for invalid_dir in ("relative/auth", "./auth", "../auth", "", "   ", bad_nul_path):
        with pytest.raises(ValidationError):
            GatewaySettingsBuilder().with_local_auth_fallback_dir(path=Path(invalid_dir)).build()

    injected_dir = tmp_path / "injected-auth"
    injected_dir.mkdir(mode=0o700)
    (injected_dir / "operator.token").write_text("Bearer hijacked-token\n", encoding="utf-8")

    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization"))
        return httpx.Response(status.HTTP_200_OK, json={"sessions": []})

    # App built with local_auth_fallback_dir=None: mutating os.environ afterwards must have ZERO effect.
    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        monkeypatch.setenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", str(injected_dir))
        client.get("/diagnostics/console/discussions")
    assert seen_auth == [None]

    # Symlinked fallback directory must fail closed (never follow directory symlink).
    symlink_dir = tmp_path / "symlink-auth"
    symlink_dir.symlink_to(injected_dir, target_is_directory=True)
    seen_auth.clear()
    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=symlink_dir)
        .with_handler(handler)
        .build_client()
    ) as sym_client:
        sym_client.get("/diagnostics/console/discussions")
    assert seen_auth == [None]
