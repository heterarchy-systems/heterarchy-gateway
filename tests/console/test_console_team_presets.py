"""Contract and boundary tests for Console Team Profile Presets REST routes and MCP tools."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_ORG_ID = "00000000-0000-7000-8000-000000000401"
_WORKSPACE_ID = "00000000-0000-7000-8000-000000000402"
_ORCH_PROFILE_ID = "00000000-0000-7000-8000-000000000410"
_OCCUPIED_PROFILE_ID = "00000000-0000-7000-8000-000000000411"
_IDLE_PROFILE_ID = "00000000-0000-7000-8000-000000000412"
_PROVISIONED_PROFILE_ID = "00000000-0000-7000-8000-000000000413"


def _profile_wire(
    *,
    profile_id: str,
    display_name: str,
    cli_engine: str,
    model_id: str,
    effort: str,
    persona_skill_id: str | None,
    request_id: str | None = None,
) -> JsonObject:
    """Build a strict ProfileResponse wire payload."""
    resolved_request_id = request_id or f"00000000-0000-7000-8999-{profile_id[-12:]}"
    return {
        "profileId": profile_id,
        "requestId": resolved_request_id,
        "stableName": f"stable-{profile_id[-4:]}",
        "displayName": display_name,
        "providerFamily": "unbound",
        "preferredModel": model_id,
        "preferredReasoning": effort,
        "personaSkillId": persona_skill_id,
        "baseCapabilities": ["quant"],
        "lifecycleState": "active",
        "creationOrigin": "user_manual",
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "lastUsedAtMs": None,
        "revision": 1,
        "executionPreference": {
            "cliEngine": cli_engine,
            "preferredModel": model_id,
            "preferredReasoning": effort,
            "capabilities": ["quant"],
            "rolePromptDigestHex": None,
        },
    }


def _call_mcp(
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
    return bool(payload["isError"]), str(payload["content"][0]["text"])


def test_team_presets_rest_and_mcp_crud_bounds_and_apply_reuses_only_unoccupied_profiles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team presets enforce 2..=8 member bounds, skip occupied profiles, reuse idle ones, and provision missing seats."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    created_profiles: list[JsonObject] = []
    created_teams: list[JsonObject] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = decode_json(request.content) if request.content else None
        if request.method == "GET" and path == f"/internal/v1/organizations/{_ORG_ID}/ledger":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organization": {
                        "organizationId": _ORG_ID,
                        "displayName": "Sky Quant",
                        "purpose": "Quant firm",
                        "state": "ACTIVE",
                        "revision": 1,
                        "orchestrator": {
                            "profileId": _ORCH_PROFILE_ID,
                            "participationId": "00000000-0000-7000-8000-000000000430",
                            "displayName": "CEO",
                        },
                        "createdAtMs": 1_700_000_000_000,
                        "updatedAtMs": 1_700_000_000_000,
                        "workspaceId": _WORKSPACE_ID,
                    },
                    "capacity": {
                        "teamsUsed": 1,
                        "teamsLimit": 4,
                        "agentsUsed": 2,
                        "agentsLimit": 20,
                        "teamMembersLimit": 8,
                    },
                    "teams": [
                        {
                            "team": {
                                "teamId": "00000000-0000-7000-8000-000000000421",
                                "workspaceId": _ORG_ID,
                                "name": "Existing Team",
                                "purpose": "Already running",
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
                                "createdAtMs": 1_700_000_000_100,
                                "updatedAtMs": 1_700_000_000_100,
                                "formedAtMs": 1_700_000_000_100,
                            },
                            "maxMembers": 2,
                            "leadership": {
                                "state": "LEADERLESS",
                                "leaderParticipationId": None,
                                "leaderProfileId": None,
                                "revision": 1,
                                "basis": "CREATED",
                                "updatedAtMs": 1_700_000_000_100,
                            },
                            "members": [
                                {
                                    "workspaceId": _ORG_ID,
                                    "teamId": "00000000-0000-7000-8000-000000000421",
                                    "participationId": "00000000-0000-7000-8000-000000000431",
                                    "profileId": _OCCUPIED_PROFILE_ID,
                                    "displayName": "국제 정세 분석가",
                                    "role": "국제 정세",
                                    "personaSkillId": "persona-geopolitics-analyst",
                                    "state": "joined",
                                    "revision": 1,
                                    "joinedAtMs": 1_700_000_000_100,
                                    "leftAtMs": None,
                                }
                            ],
                        }
                    ],
                },
            )
        if request.method == "GET" and path == "/internal/v1/agent-profiles":
            return httpx.Response(
                status.HTTP_200_OK,
                json=[
                    _profile_wire(
                        profile_id=_OCCUPIED_PROFILE_ID,
                        display_name="국제 정세 분석가",
                        cli_engine="claude",
                        model_id="claude-haiku-5-5",
                        effort="low",
                        persona_skill_id="persona-geopolitics-analyst",
                    ),
                    _profile_wire(
                        profile_id=_IDLE_PROFILE_ID,
                        display_name="거시경제 전략가",
                        cli_engine="agy",
                        model_id="gemini-4-neon",
                        effort="high",
                        persona_skill_id="persona-macro-economist",
                    ),
                ],
            )
        if request.method == "POST" and path == "/internal/v1/agent-profiles":
            assert isinstance(body, dict)
            created_profiles.append(body)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "profile": _profile_wire(
                        profile_id=_PROVISIONED_PROFILE_ID,
                        display_name=str(body["displayName"]),
                        cli_engine="claude",
                        model_id=str(body["preferredModel"]),
                        effort=str(body["preferredReasoning"]),
                        persona_skill_id=str(body["personaSkillId"]),
                        request_id=str(body["requestId"]),
                    ),
                    "created": True,
                },
            )
        if (
            request.method == "POST"
            and path == f"/internal/v1/organizations/{_ORG_ID}/teams/create"
        ):
            assert isinstance(body, dict)
            created_teams.append(body)
            echoed_team_id = str(body["teamId"])
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "team": {
                        "team": {
                            "teamId": echoed_team_id,
                            "workspaceId": _ORG_ID,
                            "name": str(body["name"]),
                            "purpose": str(body["purpose"]),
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
                        "maxMembers": int(body["maxMembers"]),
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
                                "teamId": echoed_team_id,
                                "participationId": "00000000-0000-7000-8000-000000000441",
                                "profileId": _PROVISIONED_PROFILE_ID,
                                "displayName": "국제 정세 분석가",
                                "role": "국제 정세",
                                "personaSkillId": "persona-geopolitics-analyst",
                                "state": "joined",
                                "revision": 1,
                                "joinedAtMs": 1_700_000_000_200,
                                "leftAtMs": None,
                            },
                            {
                                "workspaceId": _ORG_ID,
                                "teamId": echoed_team_id,
                                "participationId": "00000000-0000-7000-8000-000000000442",
                                "profileId": _IDLE_PROFILE_ID,
                                "displayName": "거시경제 전략가",
                                "role": "거시경제",
                                "personaSkillId": "persona-macro-economist",
                                "state": "joined",
                                "revision": 1,
                                "joinedAtMs": 1_700_000_000_200,
                                "leftAtMs": None,
                            },
                        ],
                    },
                    "capacity": {
                        "teamsUsed": 2,
                        "teamsLimit": 4,
                        "agentsUsed": 4,
                        "agentsLimit": 20,
                        "teamMembersLimit": 8,
                    },
                    "replayed": False,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with GatewayTestClientBuilder().with_test_redis().with_handler(handle).build_client() as client:
        # 1. Reject 1-member preset (violates 2..=8 team member contract).
        too_small = client.post(
            "/diagnostics/console/team-presets",
            json={
                "preset_id": "invalid-single",
                "display_name": "Single Seat",
                "description": "Must fail",
                "members": [
                    {
                        "display_name": "Solo",
                        "role_label": "Solo",
                        "cli_engine": "claude",
                        "model_id": "claude-haiku-5-5",
                        "reasoning_effort": "low",
                    }
                ],
            },
        )
        assert too_small.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 2. Save valid 2-member preset via MCP tool.
        save_err, save_text = _call_mcp(
            client,
            name="heterarchy_save_team_preset",
            arguments={
                "preset_id": "geo-macro-core",
                "display_name": "정세·매크로 리서치팀",
                "description": "지정학 충격 및 거시 레짐 분석",
                "members": [
                    {
                        "display_name": "국제 정세 분석가",
                        "role_label": "국제 정세",
                        "cli_engine": "claude",
                        "model_id": "claude-haiku-5-5",
                        "reasoning_effort": "low",
                        "persona_skill_id": "persona-geopolitics-analyst",
                    },
                    {
                        "display_name": "거시경제 전략가",
                        "role_label": "거시경제",
                        "cli_engine": "agy",
                        "model_id": "gemini-4-neon",
                        "reasoning_effort": "high",
                        "persona_skill_id": "persona-macro-economist",
                    },
                ],
            },
        )
        assert save_err is False, save_text
        saved_presets = json.loads(save_text)["presets"]
        assert len(saved_presets) == 1
        assert saved_presets[0]["preset_id"] == "geo-macro-core"

        # 3. Apply preset via REST: _OCCUPIED_PROFILE_ID is already in another team -> must create
        #    a new profile for seat 1, while reusing _IDLE_PROFILE_ID for seat 2!
        applied = client.post(
            "/diagnostics/console/team-presets/geo-macro-core/apply",
            json={"organization_id": _ORG_ID},
        )
        assert applied.status_code == status.HTTP_200_OK, applied.text
        applied_body = applied.json()
        assert applied_body["reused_profile_ids"] == [_IDLE_PROFILE_ID]
        assert applied_body["created_profile_ids"] == [_PROVISIONED_PROFILE_ID]
        assert len(created_profiles) == 1
        assert created_profiles[0]["displayName"] == "국제 정세 분석가"
        assert len(created_teams) == 1
        assert created_teams[0]["members"] == [
            {
                "profileId": _PROVISIONED_PROFILE_ID,
                "role": "국제 정세",
                "personaSkillId": "persona-geopolitics-analyst",
            },
            {
                "profileId": _IDLE_PROFILE_ID,
                "role": "거시경제",
                "personaSkillId": "persona-macro-economist",
            },
        ]

        # 4. Delete preset via MCP tool.
        del_err, del_text = _call_mcp(
            client,
            name="heterarchy_delete_team_preset",
            arguments={"preset_id": "geo-macro-core"},
        )
        assert del_err is False, del_text
        assert json.loads(del_text)["presets"] == []
