"""OAuth 2.0 discovery/registration/token flows and Streamable HTTP MCP endpoint tests."""

import json
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue
from sqlalchemy import text

from app.console.application.oauth_mcp.console_oauth_mcp_store import (
    OAuthTokenKindEnum,
    exchange_refresh_token,
    issue_tokens,
    register_client,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_oauth_mcp_orm import OAuthClientORM, OAuthTokenORM
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import OAuthClientRegistrationRequest
from app.console.utils.time_utils import now_epoch_ms
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    OAuthClientAuthMethodEnum,
    OAuthMcpBudgetEnum,
)
from tests.shared.discussion_test_builder import pkce_pair
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
    RouteResponseTable,
)
from tests.shared.postgres_test_schema import IsolatedPostgresSchema

_EXPECTED_TOOLS = [
    "heterarchy_status",
    "heterarchy_list_teams",
    "heterarchy_list_skill_packages",
    "heterarchy_list_schedules",
    "heterarchy_create_schedule",
    "heterarchy_update_schedule",
    "heterarchy_delete_schedule",
    "heterarchy_run_schedule_now",
    "heterarchy_broker_status",
    "heterarchy_list_organizations",
    "heterarchy_get_organization_ledger",
    "heterarchy_list_team_missions",
    "heterarchy_get_team_mission",
    "heterarchy_get_team_governance",
    "heterarchy_get_team_motion",
    "heterarchy_get_team_successor_selection",
    "heterarchy_list_installed_skills",
    "heterarchy_list_agent_profiles",
    "heterarchy_create_agent_profile",
    "heterarchy_update_agent_profile",
    "heterarchy_create_organization",
    "heterarchy_delete_organization",
    "heterarchy_create_organization_team",
    "heterarchy_add_organization_team_member",
    "heterarchy_delete_organization_team",
    "heterarchy_stop_organization_team",
    "heterarchy_stop_organization",
    "heterarchy_list_team_presets",
    "heterarchy_save_team_preset",
    "heterarchy_delete_team_preset",
    "heterarchy_apply_team_preset",
    "heterarchy_list_dag_runs",
    "heterarchy_stop_dag_run",
    "heterarchy_delete_dag_runs",
    "heterarchy_list_discussions",
    "heterarchy_stop_discussion",
    "heterarchy_delete_discussions",
    "heterarchy_list_item_folders",
    "heterarchy_create_item_folder",
    "heterarchy_rename_item_folder",
    "heterarchy_delete_item_folder",
    "heterarchy_move_items_to_folder",
]
_ZERO_ARG_READ_TOOLS = [
    "heterarchy_status",
    "heterarchy_list_teams",
    "heterarchy_list_skill_packages",
    "heterarchy_list_schedules",
    "heterarchy_broker_status",
    "heterarchy_list_installed_skills",
    "heterarchy_list_team_presets",
]


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Gateway client with isolated PostgreSQL persistence and isolated Redis PKCE store."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with GatewayTestClientBuilder().with_test_redis().build_client() as test_client:
        yield test_client


def _register_public_client(client: TestClient, redirect_uri: str) -> str:
    response = client.post(
        "/oauth/register",
        json={
            "client_name": "Claude",
            "redirect_uris": [redirect_uri],
            "logo_uri": "https://example.invalid/logo.png",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["token_endpoint_auth_method"] == "none"  # noqa: S105
    assert "client_secret" not in body
    assert body["redirect_uris"] == [redirect_uri]
    return str(body["client_id"])


def _authorization_code_tokens(client: TestClient) -> dict[str, str | int]:
    redirect_uri = "https://claude.ai/api/mcp/auth_callback"
    client_id = _register_public_client(client, redirect_uri)
    verifier, challenge = pkce_pair(
        verifier="heterarchy-verifier-0123456789-abcdefghijklmnopqrstuvwxyz"
    )
    authorize = client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": "xyz",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    assert authorize.status_code == 302
    location = urlsplit(authorize.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == redirect_uri
    query = parse_qs(location.query)
    assert query["state"] == ["xyz"]
    token = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200
    assert token.headers["cache-control"] == "no-store"
    body = token.json()
    assert body["token_type"] == "Bearer"  # noqa: S105
    assert body["expires_in"] == 86400
    assert body["scope"] == "mcp:tools mcp:read mcp:write"
    replay = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "code_verifier": verifier,
        },
    )
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    return body


def test_protected_resource_metadata_is_served_on_both_paths(client: TestClient) -> None:
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {
            "resource": "http://testserver/mcp",
            "authorization_servers": ["http://testserver"],
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["mcp:tools", "mcp:read", "mcp:write"],
            "resource_documentation": "http://testserver/docs",
        }

    proxied = client.get(
        "/.well-known/oauth-protected-resource/mcp",
        headers={"x-forwarded-proto": "https", "x-forwarded-host": "gw.example.com"},
    )
    assert proxied.json()["resource"] == "https://gw.example.com/mcp"
    assert proxied.json()["authorization_servers"] == ["https://gw.example.com"]


def test_authorization_server_metadata(client: TestClient) -> None:
    for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
        body = client.get(path).json()
        assert body["issuer"] == "http://testserver"
        assert body["authorization_endpoint"] == "http://testserver/oauth/authorize"
        assert body["token_endpoint"] == "http://testserver/oauth/token"  # noqa: S105
        assert body["registration_endpoint"] == "http://testserver/oauth/register"
        assert body["code_challenge_methods_supported"] == ["S256", "plain"]
        assert body["grant_types_supported"] == [
            "authorization_code",
            "client_credentials",
            "refresh_token",
        ]


def test_authorization_code_pkce_and_refresh_flow(client: TestClient) -> None:
    tokens = _authorization_code_tokens(client)
    refreshed = client.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": str(tokens["refresh_token"])},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"] != tokens["access_token"]
    reused = client.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": str(tokens["refresh_token"])},
    )
    assert reused.status_code == 400


def test_pkce_mismatch_and_foreign_redirect_are_rejected(client: TestClient) -> None:
    redirect_uri = "http://127.0.0.1:33418/callback"
    client_id = _register_public_client(client, redirect_uri)
    _verifier, challenge = pkce_pair(
        verifier="heterarchy-verifier-0123456789-abcdefghijklmnopqrstuvwxyz"
    )
    foreign = client.get(
        "/oauth/authorize",
        params={"client_id": client_id, "redirect_uri": "https://evil.invalid/cb"},
        follow_redirects=False,
    )
    assert foreign.status_code == 400
    authorize = client.get(
        "/oauth/authorize",
        params={"client_id": client_id, "redirect_uri": redirect_uri, "code_challenge": challenge},
        follow_redirects=False,
    )
    code = parse_qs(urlsplit(authorize.headers["location"]).query)["code"][0]
    bad = client.post(
        "/oauth/token",
        data={"grant_type": "authorization_code", "code": code, "code_verifier": "wrong"},
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_grant"


def test_client_credentials_grant_with_json_body(client: TestClient) -> None:
    registered = client.post(
        "/oauth/register",
        json={
            "client_name": "automation",
            "grant_types": ["client_credentials"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    ).json()
    assert registered["client_secret"]
    assert registered["client_secret_expires_at"] == 0
    denied = client.post(
        "/oauth/token",
        json={
            "grant_type": "client_credentials",
            "client_id": registered["client_id"],
            "client_secret": "nope",
        },
    )
    assert denied.status_code == 401
    assert denied.json()["error"] == "invalid_client"
    granted = client.post(
        "/oauth/token",
        json={
            "grant_type": "client_credentials",
            "client_id": registered["client_id"],
            "client_secret": registered["client_secret"],
            "scope": "mcp:read",
        },
    )
    assert granted.status_code == 200
    assert granted.json()["scope"] == "mcp:read"
    assert "refresh_token" not in granted.json()


def test_mcp_initialize_tools_list_and_tools_call(client: TestClient) -> None:
    info = client.get("/mcp").json()
    assert info["protocol_version"] == "2025-03-26"
    assert info["server_name"] == "heterarchy-gateway-mcp"
    assert info["transport"] == "streamable-http"
    assert info["tools"] == _EXPECTED_TOOLS
    assert client.get("/mcp", headers={"accept": "text/event-stream"}).status_code == 405

    init = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
        },
    ).json()
    assert init == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "heterarchy-gateway-mcp", "version": "0.3.0"},
            "instructions": init["result"]["instructions"],
        },
    }
    notified = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notified.status_code == 202
    ping = client.post("/mcp", json={"jsonrpc": "2.0", "id": "p", "method": "ping"}).json()
    assert ping == {"jsonrpc": "2.0", "id": "p", "result": {}}

    listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
    tools = listed["result"]["tools"]
    assert [tool["name"] for tool in tools] == _EXPECTED_TOOLS
    assert tools[0]["inputSchema"]["type"] == "object"
    by_name = {tool["name"]: tool for tool in tools}
    assert by_name["heterarchy_create_agent_profile"]["inputSchema"]["properties"][
        "base_capabilities"
    ]["items"] == {"type": "string"}
    members_schema = by_name["heterarchy_create_organization_team"]["inputSchema"]["properties"][
        "members"
    ]
    assert members_schema["type"] == "array"
    assert members_schema["items"]["type"] == "object"
    assert members_schema["items"]["required"] == ["profile_id"]

    teams = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "heterarchy_list_teams", "arguments": {"workspace_id": "ws-mcp"}},
        },
    ).json()
    assert teams["result"]["isError"] is False
    assert teams["result"]["content"][0]["text"] == "[]"

    for name in _ZERO_ARG_READ_TOOLS:
        called = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name}},
        ).json()
        assert called["result"]["isError"] is False, called

    unknown_tool = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope"}},
    ).json()
    assert unknown_tool["error"]["code"] == -32602
    unknown_method = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 5, "method": "resources/list"}
    ).json()
    assert unknown_method["error"]["code"] == -32601
    assert "result" not in unknown_method


def test_proxied_mcp_requires_oauth_bearer(client: TestClient) -> None:
    proxied = {"x-forwarded-proto": "https", "x-forwarded-host": "gw.example.com"}
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    denied = client.post("/mcp", json=rpc, headers=proxied)
    assert denied.status_code == 401
    assert denied.headers["www-authenticate"] == (
        'Bearer resource_metadata="https://gw.example.com/.well-known/oauth-protected-resource/mcp"'
    )
    bogus = client.post("/mcp", json=rpc, headers={"authorization": "Bearer bogus"})
    assert bogus.status_code == 401

    tokens = _authorization_code_tokens(client)
    allowed = client.post(
        "/mcp",
        json=rpc,
        headers={**proxied, "authorization": f"Bearer {tokens['access_token']}"},
    )
    assert allowed.status_code == 200
    assert len(allowed.json()["result"]["tools"]) == len(_EXPECTED_TOOLS)

    status_body = client.get("/diagnostics/console/oauth-mcp-status").json()
    assert status_body["oauth_enabled"] is True
    assert status_body["registered_clients_count"] == 1
    assert status_body["active_tokens_count"] == 1
    assert status_body["mcp_endpoint_url"] == "http://testserver/mcp"
    assert status_body["mcp_tools"] == _EXPECTED_TOOLS


@pytest.mark.asyncio
async def test_oauth_token_issue_and_refresh_prunes_expired_and_revoked_rows() -> None:
    """Issuing or rotating tokens must prune expired and revoked rows from oauth_tokens."""
    async with IsolatedPostgresSchema() as pg_schema:
        database = ConsoleDatabase.from_settings(
            settings=(
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
        )
        try:
            await database.ensure_schema()
            now_ms = now_epoch_ms()
            async with database.create_session() as session:
                session.add_all(
                    [
                        OAuthTokenORM(
                            token_sha256="a" * 64,
                            token_kind=OAuthTokenKindEnum.ACCESS.value,
                            client_id="cli-stale",
                            scope="mcp",
                            expires_at_ms=now_ms - 1_000,
                            revoked=False,
                            created_at_ms=now_ms - 2_000,
                        ),
                        OAuthTokenORM(
                            token_sha256="b" * 64,
                            token_kind=OAuthTokenKindEnum.REFRESH.value,
                            client_id="cli-stale",
                            scope="mcp",
                            expires_at_ms=now_ms + 60_000,
                            revoked=True,
                            created_at_ms=now_ms - 2_000,
                        ),
                    ]
                )
                await session.commit()

                issued = await issue_tokens(
                    session=session,
                    client_id="cli-live",
                    scope="mcp",
                    with_refresh=True,
                )
                await session.commit()
                assert issued.refresh_token is not None

                remaining_after_issue = list(
                    await session.scalars(
                        text("SELECT token_sha256 FROM oauth_tokens ORDER BY token_sha256")
                    )
                )
                assert "a" * 64 not in remaining_after_issue
                assert "b" * 64 not in remaining_after_issue
                assert len(remaining_after_issue) == 2

                rotated = await exchange_refresh_token(
                    session=session,
                    refresh_token=issued.refresh_token,
                    client_id="cli-live",
                )
                assert rotated.refresh_token is not None
                revoked_count = await session.scalar(
                    text("SELECT count(*) FROM oauth_tokens WHERE revoked IS TRUE")
                )
                total_count = await session.scalar(text("SELECT count(*) FROM oauth_tokens"))
                assert revoked_count == 0
                assert total_count == 3
        finally:
            await database.dispose()


@pytest.mark.asyncio
async def test_oauth_register_client_prunes_stale_unreferenced_clients() -> None:
    """Registering a client must prune stale unreferenced clients while keeping active or fresh ones."""
    async with IsolatedPostgresSchema() as pg_schema:
        database = ConsoleDatabase.from_settings(
            settings=(
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
        )
        try:
            await database.ensure_schema()
            now_ms = now_epoch_ms()
            now_s = now_ms // 1000
            stale_s = now_s - int(OAuthMcpBudgetEnum.STALE_CLIENT_TTL_SECONDS) - 60
            fresh_s = now_s - 60
            async with database.create_session() as session:
                session.add_all(
                    [
                        OAuthClientORM(
                            client_id="cli-stale-unused",
                            client_name="Stale Unused",
                            redirect_uris=["http://127.0.0.1/cb"],
                            grant_types=["authorization_code"],
                            response_types=["code"],
                            token_endpoint_auth_method=OAuthClientAuthMethodEnum.NONE.value,
                            client_secret_sha256=None,
                            client_id_issued_at=stale_s,
                        ),
                        OAuthClientORM(
                            client_id="cli-stale-active-token",
                            client_name="Stale Active",
                            redirect_uris=["http://127.0.0.1/cb"],
                            grant_types=["authorization_code"],
                            response_types=["code"],
                            token_endpoint_auth_method=OAuthClientAuthMethodEnum.NONE.value,
                            client_secret_sha256=None,
                            client_id_issued_at=stale_s,
                        ),
                        OAuthClientORM(
                            client_id="cli-stale-revoked-token",
                            client_name="Stale Revoked",
                            redirect_uris=["http://127.0.0.1/cb"],
                            grant_types=["authorization_code"],
                            response_types=["code"],
                            token_endpoint_auth_method=OAuthClientAuthMethodEnum.NONE.value,
                            client_secret_sha256=None,
                            client_id_issued_at=stale_s,
                        ),
                        OAuthClientORM(
                            client_id="cli-fresh-unused",
                            client_name="Fresh Unused",
                            redirect_uris=["http://127.0.0.1/cb"],
                            grant_types=["authorization_code"],
                            response_types=["code"],
                            token_endpoint_auth_method=OAuthClientAuthMethodEnum.NONE.value,
                            client_secret_sha256=None,
                            client_id_issued_at=fresh_s,
                        ),
                        OAuthTokenORM(
                            token_sha256="c" * 64,
                            token_kind=OAuthTokenKindEnum.ACCESS.value,
                            client_id="cli-stale-active-token",
                            scope="mcp",
                            expires_at_ms=now_ms + 60_000,
                            revoked=False,
                            created_at_ms=now_ms,
                        ),
                        OAuthTokenORM(
                            token_sha256="d" * 64,
                            token_kind=OAuthTokenKindEnum.ACCESS.value,
                            client_id="cli-stale-revoked-token",
                            scope="mcp",
                            expires_at_ms=now_ms + 60_000,
                            revoked=True,
                            created_at_ms=now_ms,
                        ),
                    ]
                )
                await session.commit()

                created = await register_client(
                    session=session,
                    request=OAuthClientRegistrationRequest(
                        client_name="New Client",
                        redirect_uris=["http://127.0.0.1/cb"],
                    ),
                )
                remaining = set(await session.scalars(text("SELECT client_id FROM oauth_clients")))
                assert "cli-stale-unused" not in remaining
                assert "cli-stale-revoked-token" not in remaining
                assert "cli-stale-active-token" in remaining
                assert "cli-fresh-unused" in remaining
                assert created.client_id in remaining
        finally:
            await database.dispose()


def test_mcp_teams_tool_reads_live_orchestration_for_canonical_uuid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP teams tool calls Orchestration for valid UUIDs."""
    workspace_id = "00000000-0000-7000-8000-000000000101"
    team_id = "00000000-0000-7000-8000-000000000102"
    seen_paths: list[str] = []

    def record_request(request: httpx.Request) -> None:
        seen_paths.append(request.url.path)

    team_payload: dict[str, JsonValue] = {
        "items": [
            {
                "teamId": team_id,
                "workspaceId": workspace_id,
                "name": "Core Ops",
                "purpose": "Consensus ledger",
                "state": "active",
                "revision": 3,
                "createdAtMs": 1_700_000_000_000,
                "updatedAtMs": 1_700_000_001_000,
                "formedAtMs": 1_700_000_000_500,
            }
        ],
        "truncated": False,
    }
    routes: RouteResponseTable = {
        ("GET", f"/internal/v1/workspaces/{workspace_id}/teams"): (200, team_payload),
    }

    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_route_table(routes, on_match=record_request)
        .build_client() as test_client
    ):
        teams_resp = test_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "heterarchy_list_teams",
                    "arguments": {"workspace_id": workspace_id},
                },
            },
        ).json()
        assert teams_resp["result"]["isError"] is False
        assert team_id in teams_resp["result"]["content"][0]["text"]
        assert "Core Ops" in teams_resp["result"]["content"][0]["text"]

    assert seen_paths == [
        f"/internal/v1/workspaces/{workspace_id}/teams",
    ]


def test_mcp_native_organization_tools_read_orchestration_and_surface_rejections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Organization MCP tools return Orchestration JSON and turn backend rejections into isError."""
    organization_id = "00000000-0000-7000-8000-000000000201"
    missing_id = "00000000-0000-7000-8000-000000000299"
    organization: dict[str, JsonValue] = {
        "organizationId": organization_id,
        "displayName": "Research Org",
        "purpose": "",
        "state": "ACTIVE",
        "revision": 1,
        "orchestrator": {
            "profileId": "00000000-0000-7000-8000-000000000202",
            "participationId": "00000000-0000-7000-8000-000000000203",
            "displayName": "Astra",
            "cliEngine": None,
            "modelId": None,
            "reasoningEffort": None,
        },
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "workspaceId": "00000000-0000-7000-8000-000000000204",
    }
    ledger: dict[str, JsonValue] = {
        "organization": organization,
        "capacity": {
            "teamsUsed": 0,
            "teamsLimit": 4,
            "agentsUsed": 1,
            "agentsLimit": 12,
            "teamMembersLimit": 8,
        },
        "teams": [],
    }
    routes: RouteResponseTable = {
        ("GET", "/internal/v1/organizations"): (200, {"organizations": [organization]}),
        ("GET", f"/internal/v1/organizations/{organization_id}/ledger"): (200, ledger),
        ("GET", f"/internal/v1/organizations/{missing_id}/ledger"): (
            404,
            {"code": "ORGANIZATION_NOT_FOUND", "message": "no such org", "retryable": False},
        ),
    }
    seen_paths: list[str] = []

    def record_request(request: httpx.Request) -> None:
        seen_paths.append(request.url.path)

    def call(client: TestClient, name: str, arguments: dict[str, JsonValue]) -> tuple[bool, str]:
        reply = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": name,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        ).json()
        result_body = reply["result"]
        text = result_body["content"][0]["text"]
        is_error = result_body["isError"]
        assert isinstance(text, str) and isinstance(is_error, bool)
        result = is_error, text
        return result

    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_route_table(routes, on_match=record_request)
        .build_client() as test_client
    ):
        listed = call(test_client, "heterarchy_list_organizations", {})
        found = call(
            test_client, "heterarchy_get_organization_ledger", {"organization_id": organization_id}
        )
        missing = call(
            test_client, "heterarchy_get_organization_ledger", {"organization_id": missing_id}
        )
        malformed = call(
            test_client, "heterarchy_get_organization_ledger", {"organization_id": "org-1"}
        )

    assert listed == (False, json.dumps({"organizations": [organization]}, indent=2))
    assert found == (False, json.dumps(ledger, indent=2))
    assert missing[0] is True
    assert "404 ORGANIZATION_NOT_FOUND" in missing[1]
    assert malformed[0] is True
    assert seen_paths == [
        "/internal/v1/organizations",
        f"/internal/v1/organizations/{organization_id}/ledger",
        f"/internal/v1/organizations/{missing_id}/ledger",
    ]


def test_authorize_and_token_support_rfc8707_resource_and_reject_foreign_target(
    client: TestClient,
) -> None:
    """RFC 8707 resource indicators succeed for matching MCP endpoints and fail closed otherwise."""
    redirect_uri = "https://antigravity.google/oauth-callback"
    client_id = _register_public_client(client=client, redirect_uri=redirect_uri)
    verifier, challenge = pkce_pair(
        verifier="heterarchy-verifier-0123456789-abcdefghijklmnopqrstuvwxyz"
    )
    proxied = {"x-forwarded-proto": "https", "x-forwarded-host": "gw.example.com"}

    mismatched = client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": "ag-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://evil.invalid/mcp",
        },
        headers=proxied,
        follow_redirects=False,
    )
    assert mismatched.status_code == 400
    assert "invalid_target" in mismatched.json()["detail"]

    authorized = client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": "ag-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://gw.example.com/mcp/",
        },
        headers=proxied,
        follow_redirects=False,
    )
    assert authorized.status_code == 302
    code = parse_qs(urlsplit(authorized.headers["location"]).query)["code"][0]

    exchanged = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": "https://gw.example.com/mcp",
        },
        headers=proxied,
    )
    assert exchanged.status_code == 200
    tokens = exchanged.json()

    initialized = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
        },
        headers={**proxied, "authorization": f"Bearer {tokens['access_token']}"},
    )
    assert initialized.status_code == 200

    refreshed = client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": str(tokens["refresh_token"]),
            "client_id": client_id,
            "resource": "https://gw.example.com/mcp",
        },
        headers=proxied,
    )
    assert refreshed.status_code == 200


def test_mcp_require_oauth_setting_enforces_bearer_on_local_direct_requests() -> None:
    """Setting mcp_require_oauth=True on GatewayRuntimeSettings rejects unauthenticated local /mcp."""
    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_mcp_require_oauth(enabled=True)
        .build_client() as strict_client
    ):
        denied = strict_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
        )
        assert denied.status_code == 401
        assert "www-authenticate" in denied.headers
        tokens = _authorization_code_tokens(strict_client)
        allowed = strict_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
            headers={"authorization": f"Bearer {tokens['access_token']}"},
        )
        assert allowed.status_code == 200
        assert allowed.json() == {"jsonrpc": "2.0", "id": 2, "result": {}}
