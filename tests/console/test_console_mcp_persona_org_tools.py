"""Focused Streamable HTTP MCP tests for installed skills, Agent Profiles, and Native Organizations."""

import json
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

import app.console.application.oauth_mcp.tools.console_mcp_skill_tools_app as skill_tools_module
from app.console.schema.hub.console_hub_schema import ClientSkillItem
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import decode_json
from tests.console.test_console_project_scope import _b64_nopad, _setup_operator_auth
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_PROJECT_ID = "5b1c3f0e-2a4d-4e6f-8a9b-0c1d2e3f4a5b"
_WORKSPACE_ID = "5b1c3f0e-2a4d-4e6f-8a9b-0c1d2e3f4a5b"
_ORG_ID = "00000000-0000-7000-8000-000000000301"
_TEAM_ID = "00000000-0000-7000-8000-000000000302"
_PROFILE_ID = "00000000-0000-7000-8000-000000000303"
_PROFILE_B_ID = "00000000-0000-7000-8000-000000000304"
_PARTICIPATION_ORCH = "00000000-0000-7000-8000-000000000305"
_PARTICIPATION_A = "00000000-0000-7000-8000-000000000306"
_PARTICIPATION_B = "00000000-0000-7000-8000-000000000307"


def _call_mcp_tool(
    client: TestClient,
    *,
    name: str,
    arguments: dict[str, JsonValue],
) -> tuple[bool, str]:
    """Invoke POST /mcp tools/call and return (isError, text)."""
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": name,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert reply.status_code == status.HTTP_200_OK, reply.text
    payload = reply.json()["result"]
    is_error = payload["isError"]
    text = payload["content"][0]["text"]
    assert isinstance(is_error, bool) and isinstance(text, str)
    return is_error, text


def test_mcp_list_installed_skills_deduplicates_clients_and_filters_personas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """heterarchy_list_installed_skills merges Antigravity+Codex skills and tags persona-*."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    monkeypatch.setattr(
        skill_tools_module,
        "read_antigravity_skills",
        lambda: [
            ClientSkillItem(
                id="persona-quant-ceo",
                name="Quant CEO",
                client="antigravity",
                description="Investment CEO mission persona.",
                source_path="/agy/persona-quant-ceo/SKILL.md",
            ),
            ClientSkillItem(
                id="codegraph-operator",
                name="CodeGraph",
                client="antigravity",
                description="Graph-backed code navigation.",
                source_path="/agy/codegraph-operator/SKILL.md",
            ),
        ],
    )
    monkeypatch.setattr(
        skill_tools_module,
        "read_codex_skills",
        lambda: [
            ClientSkillItem(
                id="persona-quant-ceo",
                name="Quant CEO",
                client="codex",
                description="Investment CEO mission persona.",
                source_path="/codex/persona-quant-ceo/SKILL.md",
            ),
            ClientSkillItem(
                id="persona-risk-underwriter",
                name="Risk Underwriter",
                client="codex",
                description="Independent strategy risk veto.",
                source_path="/codex/persona-risk-underwriter/SKILL.md",
            ),
        ],
    )
    with GatewayTestClientBuilder().with_test_redis().build_client() as client:
        is_err, all_text = _call_mcp_tool(
            client, name="heterarchy_list_installed_skills", arguments={}
        )
        only_err, only_text = _call_mcp_tool(
            client,
            name="heterarchy_list_installed_skills",
            arguments={"only_personas": True},
        )

    assert is_err is False
    parsed = json.loads(all_text)
    assert parsed["total"] == 3
    assert parsed["persona_count"] == 2
    assert parsed["skills"] == [
        {
            "id": "persona-quant-ceo",
            "name": "Quant CEO",
            "description": "Investment CEO mission persona.",
            "clients": ["antigravity", "codex"],
            "is_persona": True,
        },
        {
            "id": "persona-risk-underwriter",
            "name": "Risk Underwriter",
            "description": "Independent strategy risk veto.",
            "clients": ["codex"],
            "is_persona": True,
        },
        {
            "id": "codegraph-operator",
            "name": "CodeGraph",
            "description": "Graph-backed code navigation.",
            "clients": ["antigravity"],
            "is_persona": False,
        },
    ]
    assert only_err is False
    parsed_only = json.loads(only_text)
    assert [item["id"] for item in parsed_only["skills"]] == [
        "persona-quant-ceo",
        "persona-risk-underwriter",
    ]


def test_mcp_agent_profile_tools_list_create_update_and_reject_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Profile MCP tools auto-fill requestId/stableName, build executionPreference, and validate."""
    captured: list[tuple[str, str, str, JsonValue | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue | None = decode_json(request.content) if request.content else None
        captured.append((request.method, request.url.path, request.url.query.decode("ascii"), body))
        if request.method == "POST" and request.url.path == "/internal/v1/agent-profiles":
            assert isinstance(body, dict)
            profile: JsonObject = {
                "profileId": _PROFILE_ID,
                "requestId": body["requestId"],
                "stableName": body["stableName"],
                "displayName": body["displayName"],
                "providerFamily": "unbound",
                "preferredModel": body["preferredModel"],
                "preferredReasoning": body["preferredReasoning"],
                "personaSkillId": body["personaSkillId"],
                "baseCapabilities": body["baseCapabilities"],
                "lifecycleState": "active",
                "creationOrigin": "user_manual",
                "createdAtMs": 1_700_000_000_000,
                "updatedAtMs": 1_700_000_000_000,
                "lastUsedAtMs": None,
                "revision": 1,
                "executionPreference": body["executionPreference"],
            }
            return httpx.Response(
                status.HTTP_201_CREATED, json={"profile": profile, "created": True}
            )
        if request.method == "GET" and request.url.path == "/internal/v1/agent-profiles":
            return httpx.Response(
                status.HTTP_200_OK,
                json=[
                    {
                        "profileId": _PROFILE_ID,
                        "requestId": "00000000-0000-7000-8000-000000000399",
                        "stableName": "quant-ceo",
                        "displayName": "Quant CEO",
                        "providerFamily": "unbound",
                        "preferredModel": "gemini-4-hydrogen",
                        "preferredReasoning": "extra",
                        "personaSkillId": "persona-quant-ceo",
                        "baseCapabilities": ["governance"],
                        "lifecycleState": "active",
                        "creationOrigin": "user_manual",
                        "createdAtMs": 1_700_000_000_000,
                        "updatedAtMs": 1_700_000_000_000,
                        "lastUsedAtMs": None,
                        "revision": 1,
                        "executionPreference": None,
                    }
                ],
            )
        if (
            request.method == "PUT"
            and request.url.path == f"/internal/v1/agent-profiles/{_PROFILE_ID}/configuration"
        ):
            assert isinstance(body, dict)
            caps = body["baseCapabilities"]
            assert isinstance(caps, list)
            sorted_caps: list[JsonValue] = sorted(c for c in caps if isinstance(c, str))
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "requestId": body["requestId"],
                    "expectedRevision": body["expectedRevision"],
                    "kind": "update",
                    "replayed": False,
                    "profile": {
                        "profileId": _PROFILE_ID,
                        "requestId": "00000000-0000-7000-8000-000000000399",
                        "stableName": "quant-ceo",
                        "displayName": body["displayName"],
                        "providerFamily": "unbound",
                        "preferredModel": body["preferredModel"],
                        "preferredReasoning": body["preferredReasoning"],
                        "personaSkillId": body["personaSkillId"],
                        "baseCapabilities": sorted_caps,
                        "lifecycleState": "active",
                        "creationOrigin": "user_manual",
                        "createdAtMs": 1_700_000_000_000,
                        "updatedAtMs": 1_700_000_001_000,
                        "lastUsedAtMs": None,
                        "revision": 2,
                        "executionPreference": body["executionPreference"],
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    with GatewayTestClientBuilder().with_test_redis().with_handler(handle).build_client() as client:
        create_err, create_text = _call_mcp_tool(
            client,
            name="heterarchy_create_agent_profile",
            arguments={
                "display_name": "Quant CEO",
                "preferred_model": "gemini-4-hydrogen",
                "preferred_reasoning": "extra",
                "persona_skill_id": "persona-quant-ceo",
                "base_capabilities": ["governance"],
                "cli_engine": "agy",
            },
        )
        list_err, list_text = _call_mcp_tool(
            client,
            name="heterarchy_list_agent_profiles",
            arguments={"limit": 10},
        )
        update_err, update_text = _call_mcp_tool(
            client,
            name="heterarchy_update_agent_profile",
            arguments={
                "profile_id": _PROFILE_ID,
                "expected_revision": 1,
                "display_name": "Quant CEO v2",
                "preferred_model": "gpt-6-luna",
                "preferred_reasoning": "max",
                "persona_skill_id": "persona-loss-controller",
                "base_capabilities": ["risk", "alpha"],
            },
        )
        bad_persona_err, _ = _call_mcp_tool(
            client,
            name="heterarchy_create_agent_profile",
            arguments={"display_name": "Bad", "persona_skill_id": "INVALID_SKILL"},
        )
        bad_engine_err, _ = _call_mcp_tool(
            client,
            name="heterarchy_create_agent_profile",
            arguments={"display_name": "No Model", "cli_engine": "agy"},
        )

    assert create_err is False, create_text
    created = json.loads(create_text)
    assert created["created"] is True
    assert created["profile"]["stableName"] == "quant-ceo"
    assert created["profile"]["personaSkillId"] == "persona-quant-ceo"
    assert created["profile"]["executionPreference"] == {
        "cliEngine": "agy",
        "preferredModel": "gemini-4-hydrogen",
        "preferredReasoning": "extra",
        "capabilities": ["governance"],
        "rolePromptDigestHex": None,
    }
    assert list_err is False, list_text
    listed = json.loads(list_text)
    assert len(listed) == 1
    assert listed[0]["personaSkillId"] == "persona-quant-ceo"
    assert update_err is False, update_text
    updated = json.loads(update_text)
    assert updated["profile"]["revision"] == 2
    assert updated["profile"]["personaSkillId"] == "persona-loss-controller"
    assert bad_persona_err is True
    assert bad_engine_err is True
    assert [(m, p, q) for m, p, q, _ in captured] == [
        ("POST", "/internal/v1/agent-profiles", ""),
        ("GET", "/internal/v1/agent-profiles", "limit=10"),
        ("PUT", f"/internal/v1/agent-profiles/{_PROFILE_ID}/configuration", ""),
    ]
    create_body = captured[0][3]
    assert isinstance(create_body, dict) and isinstance(create_body["requestId"], str)
    assert UUID(create_body["requestId"]).int != 0


def test_mcp_native_organization_and_team_mutation_tools_with_persona_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Organization/Team MCP tools provision project org and forward per-member personaSkillId."""
    _setup_operator_auth(tmp_path, monkeypatch)
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    project_dir = tmp_path / "quant-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    location_id = str(uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}"))
    locator = f"hf1:{location_id}:1:{_b64_nopad(resolved_dir.name)}"
    fingerprint = "aaaa1111bbbb2222cccc3333dddd4444"
    scope: JsonObject = {
        "workspaceId": _WORKSPACE_ID,
        "locationId": location_id,
        "locationRevision": 1,
        "workspaceRevision": 1,
        "locator": locator,
        "active": True,
        "revision": 1,
        "generation": 1,
        "updatedAtMs": 1_700_000_000_200,
        "replayed": False,
    }
    captured_posts: list[tuple[str, JsonObject]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = decode_json(request.content) if request.content else None
        path = request.url.path
        if path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": locator,
                        "root_fingerprint": fingerprint,
                        "workspace": {
                            "workspace_id": _WORKSPACE_ID,
                            "workspace_revision": 1,
                            "location_id": location_id,
                            "root_path_base64": _b64_nopad(str(resolved_dir)),
                            "root_fingerprint": fingerprint,
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[] if request.method == "GET" else scope)
        if path == f"/internal/v1/workspaces/{_WORKSPACE_ID}/scopes":
            return httpx.Response(
                status.HTTP_200_OK, json={"workspaceId": _WORKSPACE_ID, "scope": scope}
            )
        if path == "/internal/v1/organizations/create":
            assert isinstance(body, dict)
            captured_posts.append((path, body))
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "organization": {
                        "organizationId": body["organizationId"],
                        "displayName": body["displayName"],
                        "purpose": body["purpose"],
                        "state": "ACTIVE",
                        "revision": 1,
                        "orchestrator": {
                            "profileId": body["orchestratorProfileId"],
                            "participationId": _PARTICIPATION_ORCH,
                            "displayName": "Quant CEO",
                        },
                        "createdAtMs": 1_700_000_000_100,
                        "updatedAtMs": 1_700_000_000_100,
                        "workspaceId": _WORKSPACE_ID,
                    },
                    "replayed": False,
                },
            )
        if path == f"/internal/v1/organizations/{_ORG_ID}/teams/create":
            assert isinstance(body, dict)
            captured_posts.append((path, body))
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "team": {
                        "team": {
                            "teamId": body["teamId"],
                            "workspaceId": _ORG_ID,
                            "name": body["name"],
                            "purpose": body["purpose"],
                            "state": "active",
                            "revision": 1,
                            "createdBy": {
                                "key": "operator",
                                "displayName": "Operator",
                                "participationId": None,
                                "profileId": None,
                                "participantId": None,
                                "sessionId": None,
                            },
                            "createdAtMs": 1_700_000_000_200,
                            "updatedAtMs": 1_700_000_000_200,
                            "formedAtMs": 1_700_000_000_200,
                        },
                        "maxMembers": body["maxMembers"],
                        "leadership": {
                            "state": "LEADERLESS",
                            "leaderParticipationId": None,
                            "leaderProfileId": None,
                            "revision": 1,
                            "basis": "CREATED",
                            "updatedAtMs": 1_700_000_000_200,
                        },
                        "members": [
                            {
                                "workspaceId": _ORG_ID,
                                "teamId": body["teamId"],
                                "participationId": _PARTICIPATION_A,
                                "profileId": _PROFILE_ID,
                                "displayName": "Backtester",
                                "role": "Backtester",
                                "personaSkillId": "persona-quant-backtester",
                                "state": "joined",
                                "revision": 1,
                                "joinedAtMs": 1_700_000_000_200,
                                "leftAtMs": None,
                            }
                        ],
                    },
                    "capacity": {
                        "teamsUsed": 1,
                        "teamsLimit": 4,
                        "agentsUsed": 2,
                        "agentsLimit": 12,
                        "teamMembersLimit": 8,
                    },
                    "replayed": False,
                },
            )
        if path == f"/internal/v1/organizations/{_ORG_ID}/teams/{_TEAM_ID}/members/add":
            assert isinstance(body, dict)
            captured_posts.append((path, body))
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "team": {
                        "team": {
                            "teamId": _TEAM_ID,
                            "workspaceId": _ORG_ID,
                            "name": "Quant Research",
                            "purpose": "Alpha research",
                            "state": "active",
                            "revision": 2,
                            "createdBy": {
                                "key": "operator",
                                "displayName": "Operator",
                                "participationId": None,
                                "profileId": None,
                                "participantId": None,
                                "sessionId": None,
                            },
                            "createdAtMs": 1_700_000_000_200,
                            "updatedAtMs": 1_700_000_000_300,
                            "formedAtMs": 1_700_000_000_200,
                        },
                        "maxMembers": 2,
                        "leadership": {
                            "state": "LEADERLESS",
                            "leaderParticipationId": None,
                            "leaderProfileId": None,
                            "revision": 1,
                            "basis": "CREATED",
                            "updatedAtMs": 1_700_000_000_200,
                        },
                        "members": [
                            {
                                "workspaceId": _ORG_ID,
                                "teamId": _TEAM_ID,
                                "participationId": _PARTICIPATION_A,
                                "profileId": _PROFILE_ID,
                                "displayName": "Backtester",
                                "role": "Backtester",
                                "personaSkillId": "persona-quant-backtester",
                                "state": "joined",
                                "revision": 1,
                                "joinedAtMs": 1_700_000_000_200,
                                "leftAtMs": None,
                            },
                            {
                                "workspaceId": _ORG_ID,
                                "teamId": _TEAM_ID,
                                "participationId": _PARTICIPATION_B,
                                "profileId": _PROFILE_B_ID,
                                "displayName": "Risk",
                                "role": "Underwriter",
                                "personaSkillId": "persona-risk-underwriter",
                                "state": "joined",
                                "revision": 1,
                                "joinedAtMs": 1_700_000_000_300,
                                "leftAtMs": None,
                            },
                        ],
                    },
                    "capacity": {
                        "teamsUsed": 1,
                        "teamsLimit": 4,
                        "agentsUsed": 3,
                        "agentsLimit": 12,
                        "teamMembersLimit": 8,
                    },
                    "replayed": False,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_handler(handle)
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .build_client() as client
    ):
        registered = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_ID,
                "display_name": "Quant Repo",
                "host_path": str(project_dir),
            },
        )
        assert registered.status_code == status.HTTP_200_OK, registered.text

        org_err, org_text = _call_mcp_tool(
            client,
            name="heterarchy_create_organization",
            arguments={
                "project_id": _PROJECT_ID,
                "display_name": "Quant Fund Org",
                "purpose": "Autonomous multi-strategy research",
                "orchestrator_profile_id": _PROFILE_ID,
                "organization_id": _ORG_ID,
            },
        )
        team_err, team_text = _call_mcp_tool(
            client,
            name="heterarchy_create_organization_team",
            arguments={
                "organization_id": _ORG_ID,
                "team_id": _TEAM_ID,
                "name": "Quant Research",
                "purpose": "Alpha research",
                "members": [
                    {
                        "profile_id": _PROFILE_ID,
                        "role": "Backtester",
                        "persona_skill_id": "persona-quant-backtester",
                    }
                ],
            },
        )
        add_err, add_text = _call_mcp_tool(
            client,
            name="heterarchy_add_organization_team_member",
            arguments={
                "organization_id": _ORG_ID,
                "team_id": _TEAM_ID,
                "expected_team_revision": 1,
                "profile_id": _PROFILE_B_ID,
                "role": "Underwriter",
                "persona_skill_id": "persona-risk-underwriter",
            },
        )
        bad_member_err, _ = _call_mcp_tool(
            client,
            name="heterarchy_create_organization_team",
            arguments={
                "organization_id": _ORG_ID,
                "name": "Bad Team",
                "purpose": "",
                "members": [{"profile_id": _PROFILE_ID, "unknown_key": "nope"}],
            },
        )

    assert org_err is False, org_text
    assert json.loads(org_text)["organization"]["organizationId"] == _ORG_ID
    assert team_err is False, team_text
    team_json = json.loads(team_text)
    assert team_json["team"]["maxMembers"] == 2
    assert team_json["team"]["members"][0]["personaSkillId"] == "persona-quant-backtester"
    assert add_err is False, add_text
    add_json = json.loads(add_text)
    assert add_json["team"]["members"][1]["personaSkillId"] == "persona-risk-underwriter"
    assert bad_member_err is True
    assert [path for path, _ in captured_posts] == [
        "/internal/v1/organizations/create",
        f"/internal/v1/organizations/{_ORG_ID}/teams/create",
        f"/internal/v1/organizations/{_ORG_ID}/teams/{_TEAM_ID}/members/add",
    ]
    assert captured_posts[1][1]["maxMembers"] == 2
    assert captured_posts[1][1]["members"] == [
        {
            "profileId": _PROFILE_ID,
            "role": "Backtester",
            "personaSkillId": "persona-quant-backtester",
        }
    ]
    assert captured_posts[2][1]["personaSkillId"] == "persona-risk-underwriter"


def test_mcp_create_organization_surfaces_unknown_project_as_is_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown project_id in heterarchy_create_organization returns structured isError=True."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    routes: RouteResponseTable = {}
    with (
        GatewayTestClientBuilder()
        .with_test_redis()
        .with_route_table(routes, on_match=None)
        .build_client() as client
    ):
        is_err, text = _call_mcp_tool(
            client,
            name="heterarchy_create_organization",
            arguments={
                "project_id": "nonexistent-project",
                "display_name": "Missing Org",
                "purpose": "",
                "orchestrator_profile_id": _PROFILE_ID,
            },
        )
    assert is_err is True
    assert "PROJECT_NOT_FOUND" in text


def test_mcp_delete_organization_calls_authoritative_hard_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """heterarchy_delete_organization calls DELETE /internal/v1/organizations/{id} and cleans Console."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    deleted_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "DELETE"
            and request.url.path == f"/internal/v1/organizations/{_ORG_ID}"
        ):
            deleted_paths.append(request.url.path)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organizationId": _ORG_ID,
                    "deleted": True,
                    "deletedDagRunIds": [],
                    "deletedTeamIds": [_TEAM_ID],
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder().with_test_redis().with_handler(handler).build_client() as client
    ):
        is_err, text = _call_mcp_tool(
            client,
            name="heterarchy_delete_organization",
            arguments={"organization_id": _ORG_ID},
        )
    assert is_err is False, text
    parsed = json.loads(text)
    assert parsed["organization_id"] == _ORG_ID
    assert parsed["deleted"] is True
    assert parsed["deleted_team_ids"] == [_TEAM_ID]
    assert deleted_paths == [f"/internal/v1/organizations/{_ORG_ID}"]
