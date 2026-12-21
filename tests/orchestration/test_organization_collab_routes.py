"""Contract tests for 2-tier Organization Collaboration BFF routes and R2 MCP injection."""

from pathlib import Path

import httpx
import pytest
from fastapi import status
from pydantic import JsonValue, ValidationError

from app.orchestration.schema.organization_collab.orchestration_organization_collab_request_schema import (
    OrganizationCollabCandidateIntentSchema,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_ORGANIZATION_ID = "00000000-0000-7000-8000-000000000201"
_OTHER_ORGANIZATION_ID = "00000000-0000-7000-8000-000000000299"
_WORKSPACE_ID = "00000000-0000-7000-8000-000000000202"
_OTHER_WORKSPACE_ID = "00000000-0000-7000-8000-000000000298"
_REQUEST_ID = "00000000-0000-7000-8000-000000000203"
_SESSION_ID = "00000000-0000-7000-8000-000000000204"
_OTHER_SESSION_ID = "00000000-0000-7000-8000-000000000297"
_TEAM_A_ID = "00000000-0000-7000-8000-000000000205"
_TEAM_B_ID = "00000000-0000-7000-8000-000000000206"
_TEAM_C_ID = "00000000-0000-7000-8000-00000000020d"
_TEAM_D_ID = "00000000-0000-7000-8000-00000000020e"
_CANDIDATE_PROFILE_ID = "00000000-0000-7000-8000-00000000020f"
_CANDIDATE_ACTIVITY_ID = "00000000-0000-7000-8000-000000000210"
_CANDIDATE_GOAL_ID = "00000000-0000-7000-8000-000000000211"
_CANDIDATE_NODE_ID = "00000000-0000-7000-8000-000000000212"
_CANDIDATE_LEASE_ID = "00000000-0000-7000-8000-000000000213"
_DAG_RUN_A_ID = "00000000-0000-7000-8000-000000000207"
_DAG_RUN_B_ID = "00000000-0000-7000-8000-000000000208"
_PACKET_1_ID = "00000000-0000-7000-8000-000000000209"
_PACKET_2_ID = "00000000-0000-7000-8000-00000000020a"
_RECEIPT_1_ID = "00000000-0000-7000-8000-00000000020b"
_INBOX_ITEM_ID = "00000000-0000-7000-8000-00000000020c"

_PUBLIC_BASE = f"/orchestrations/organizations/{_ORGANIZATION_ID}/collaborations"
_SOURCE_BASE = f"/v1/organizations/{_ORGANIZATION_ID}/collaborations"


def _session_payload(
    *,
    collab_session_id: str = _SESSION_ID,
    organization_id: str = _ORGANIZATION_ID,
    workspace_id: str = _WORKSPACE_ID,
    request_id: str = _REQUEST_ID,
    state: str = "ACTIVE",
    selection_mode: str = "CEO_AUTONOMOUS",
    ceo_full_delegation: bool = False,
    peer_rejection_count: int = 0,
    human_review_reason: str | None = None,
    owner_inbox_item_id: str | None = None,
    created_at_ms: int = 1_700_000_000_000,
    updated_at_ms: int = 1_700_000_005_000,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "collabSessionId": collab_session_id,
        "organizationId": organization_id,
        "workspaceId": workspace_id,
        "requestId": request_id,
        "title": "Cross-Team Architecture Review",
        "prompt": "Coordinate design and verification across teams",
        "state": state,
        "selectionMode": selection_mode,
        "selectedTeamIds": [_TEAM_A_ID, _TEAM_B_ID],
        "ceoFullDelegation": ceo_full_delegation,
        "maxPeerRejectionRounds": 2,
        "peerRejectionCount": peer_rejection_count,
        "humanReviewReason": human_review_reason,
        "ownerInboxItemId": owner_inbox_item_id,
        "createdAtMs": created_at_ms,
        "updatedAtMs": updated_at_ms,
    }
    return result


def _inspection_payload(
    *,
    collab_session_id: str = _SESSION_ID,
    organization_id: str = _ORGANIZATION_ID,
    workspace_id: str = _WORKSPACE_ID,
    request_id: str = _REQUEST_ID,
    ceo_full_delegation: bool = False,
    state: str = "ACTIVE",
    packet_session_id: str | None = None,
    receipt_session_id: str | None = None,
    updated_at_ms: int = 1_700_000_005_000,
) -> dict[str, JsonValue]:
    effective_packet_session = packet_session_id or collab_session_id
    effective_receipt_session = receipt_session_id or collab_session_id
    result: dict[str, JsonValue] = {
        "session": _session_payload(
            collab_session_id=collab_session_id,
            organization_id=organization_id,
            workspace_id=workspace_id,
            request_id=request_id,
            state=state,
            ceo_full_delegation=ceo_full_delegation,
            updated_at_ms=updated_at_ms,
        ),
        "teamRuns": [
            {
                "teamRunOrdinal": 1,
                "teamId": _TEAM_A_ID,
                "teamName": "Architecture Team",
                "dagRunId": _DAG_RUN_A_ID,
                "attemptRound": 1,
                "runState": "SETTLED",
                "worktreeRef": "refs/heterarchy/team-a",
                "promotedCommitOid": "a" * 40,
                "startedAtMs": 1_700_000_001_000,
                "settledAtMs": 1_700_000_003_000,
            },
            {
                "teamRunOrdinal": 2,
                "teamId": _TEAM_B_ID,
                "teamName": "Verification Team",
                "dagRunId": _DAG_RUN_B_ID,
                "attemptRound": 1,
                "runState": "FAILED",
                "worktreeRef": None,
                "promotedCommitOid": None,
                "startedAtMs": 1_700_000_003_500,
                "settledAtMs": None,
            },
        ],
        "packets": [
            {
                "packetId": _PACKET_1_ID,
                "collabSessionId": effective_packet_session,
                "seq": 1,
                "packetKind": "CEO_DISPATCH",
                "sourceDagRunId": None,
                "fromUnitKind": "ORCHESTRATOR",
                "fromTeamId": None,
                "fromDisplayName": "Team-Orchestrator",
                "toUnitKind": "TEAM",
                "toTeamId": _TEAM_A_ID,
                "toDisplayName": "Architecture Team",
                "summary": "Initial dispatch",
                "bodyMarkdown": "Produce specification and verification plan.",
                "decisionRequest": None,
                "riskAndStatus": None,
                "acceptanceCriteria": ["Schema validated", "Zero regressions"],
                "worktreeSnapshotOid": None,
                "createdAtMs": 1_700_000_001_000,
            },
            {
                "packetId": _PACKET_2_ID,
                "collabSessionId": effective_packet_session,
                "seq": 2,
                "packetKind": "EXECUTIVE_REPORT",
                "sourceDagRunId": _DAG_RUN_A_ID,
                "fromUnitKind": "TEAM",
                "fromTeamId": _TEAM_A_ID,
                "fromDisplayName": "Architecture Team",
                "toUnitKind": "ORCHESTRATOR",
                "toTeamId": None,
                "toDisplayName": "Team-Orchestrator",
                "summary": "Executive milestone complete",
                "bodyMarkdown": "Spec delivered cleanly.",
                "decisionRequest": "Approve handoff",
                "riskAndStatus": "LOW",
                "acceptanceCriteria": [],
                "worktreeSnapshotOid": "b" * 40,
                "createdAtMs": 1_700_000_003_000,
            },
        ],
        "delegatedReceipts": [
            {
                "receiptId": _RECEIPT_1_ID,
                "collabSessionId": effective_receipt_session,
                "seq": 1,
                "triggerReason": "FINAL_COLLAB_SIGN_OFF",
                "decisionSummary": "Signed off within workspace sandbox",
                "rationaleMarkdown": "All acceptance criteria verified.",
                "withinWorkspaceSandbox": True,
                "recordedAtMs": 1_700_000_004_000,
            }
        ],
    }
    return result


def _candidate_intent_payload(
    *,
    team_id: str = _TEAM_A_ID,
    allowed_paths: list[JsonValue] | None = None,
) -> dict[str, JsonValue]:
    """Build a synthetic exact candidate scope for request-boundary tests."""
    result: dict[str, JsonValue] = {
        "teamId": team_id,
        "memberProfileId": _CANDIDATE_PROFILE_ID,
        "activityId": _CANDIDATE_ACTIVITY_ID,
        "goalId": _CANDIDATE_GOAL_ID,
        "expectedGoalRevision": 1,
        "dagRevision": 2,
        "nodeId": _CANDIDATE_NODE_ID,
        "expectedNodeRevision": 3,
        "writerLeaseId": _CANDIDATE_LEASE_ID,
        "expectedWriterLeaseRevision": 4,
        "expectedAgentRevision": 5,
        "scopedSource": {
            "repositories": [
                {
                    "root": ".",
                    "expectedHeadCommitOid": "a" * 40,
                    "untrackedPaths": [],
                }
            ]
        },
        "allowedPaths": allowed_paths if allowed_paths is not None else ["src/main.rs"],
    }
    return result


def test_candidate_intent_schema_requires_positive_agent_instance_revision() -> None:
    valid_payload = _candidate_intent_payload()
    valid_schema = OrganizationCollabCandidateIntentSchema.model_validate(valid_payload)
    assert valid_schema.expected_agent_revision == 5

    invalid_payload = valid_payload | {"expectedAgentRevision": 0}
    with pytest.raises(ValidationError):
        OrganizationCollabCandidateIntentSchema.model_validate(invalid_payload)


def test_organization_collab_launch_injects_r2_mcp_and_forwards_delegation(tmp_path: Path) -> None:
    local_mcp = tmp_path / "heterarchy-alexandria-mcp"
    local_mcp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    local_mcp.chmod(0o755)
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    other_ws_dir = tmp_path / "other_ws"
    other_ws_dir.mkdir(parents=True, exist_ok=True)

    runner_sync_bodies: list[JsonObject] = []
    launch_bodies: list[JsonObject] = []
    runner_should_fail = False
    next_status = 201
    next_ceo_delegation = False

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            decoded = decode_json(request.content)
            assert isinstance(decoded, dict)
            runner_sync_bodies.append(decoded)
            if runner_should_fail:
                return httpx.Response(503, json={"detail": "runner unavailable"}, request=request)
            return httpx.Response(200, json=decoded, request=request)
        if request.method == "POST" and request.url.path == f"{_SOURCE_BASE}/launch":
            decoded = decode_json(request.content)
            assert isinstance(decoded, dict)
            launch_bodies.append(decoded)
            assert request.headers.get("authorization") == "Bearer operator-token"
            return httpx.Response(
                next_status,
                json=_inspection_payload(ceo_full_delegation=next_ceo_delegation),
                request=request,
            )
        return httpx.Response(404, json={"detail": "unexpected"}, request=request)

    with (
        GatewayTestClientBuilder()
        .with_handler(handler)
        .with_runner_config_handler(handler)
        .build_client() as client
    ):
        client.headers.update({"Authorization": "Bearer operator-token"})
        for proj_id, proj_dir in ((_WORKSPACE_ID, ws_dir), (_OTHER_WORKSPACE_ID, other_ws_dir)):
            reg = client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": proj_id,
                    "display_name": proj_dir.name,
                    "host_path": str(proj_dir),
                },
            )
            assert reg.status_code == status.HTTP_200_OK, reg.text

        registrations: dict[str, JsonObject] = {
            "alexandria": {
                "serverId": "alexandria",
                "displayName": "Alexandria",
                "transport": "stdio",
                "command": str(local_mcp),
                "args": [],
                "accessClass": "read_only",
                "scope": "global",
                "enabled": True,
            },
            "ws_http": {
                "serverId": "ws_http",
                "displayName": "Workspace HTTP",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "write_capable",
                "scope": "workspace",
                "workspaceIds": [_WORKSPACE_ID],
                "enabled": True,
            },
            "disabled_ws": {
                "serverId": "disabled_ws",
                "displayName": "Disabled",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8788/mcp",
                "accessClass": "read_only",
                "scope": "workspace",
                "workspaceIds": [_WORKSPACE_ID],
                "enabled": False,
            },
            "foreign_ws": {
                "serverId": "foreign_ws",
                "displayName": "Foreign",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8789/mcp",
                "accessClass": "read_only",
                "scope": "workspace",
                "workspaceIds": [_OTHER_WORKSPACE_ID],
                "enabled": True,
            },
        }
        for server_id, reg_body in registrations.items():
            put_resp = client.put(
                f"/diagnostics/console/mcp-registry/{server_id}",
                json=reg_body,
            )
            assert put_resp.status_code == status.HTTP_200_OK, (server_id, put_resp.text)

        runner_sync_bodies.clear()
        minimal_resp = client.post(
            f"{_PUBLIC_BASE}/launch",
            json={
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Coordinate design and verification across teams",
            },
        )
        assert minimal_resp.status_code == status.HTTP_201_CREATED, minimal_resp.text
        assert len(runner_sync_bodies) == 1
        assert len(launch_bodies) == 1
        forwarded_minimal = launch_bodies[0]
        assert forwarded_minimal["ceoFullDelegation"] is False
        assert "teamIds" not in forwarded_minimal
        forwarded_mcp = forwarded_minimal.get("mcpServers")
        assert isinstance(forwarded_mcp, list)
        by_id: dict[str, JsonObject] = {}
        for item in forwarded_mcp:
            assert isinstance(item, dict)
            item_id = item.get("serverId")
            assert isinstance(item_id, str)
            by_id[item_id] = item
        assert by_id == {
            "alexandria": {
                "serverId": "alexandria",
                "transport": "stdio",
                "command": str(local_mcp),
                "accessClass": "read_only",
            },
            "ws_http": {
                "serverId": "ws_http",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:8787/mcp",
                "accessClass": "write_capable",
            },
        }

        runner_should_fail = True
        next_status = 200
        next_ceo_delegation = True
        explicit_resp = client.post(
            f"{_PUBLIC_BASE}/launch",
            json={
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "title": "Explicit Full Delegation",
                "prompt": "Run full delegated arbitration",
                "teamIds": [_TEAM_A_ID, _TEAM_B_ID],
                "ceoFullDelegation": True,
                "maxPeerRejectionRounds": 3,
                "permissions": {
                    "allowWorkspaceWrite": True,
                    "allowLocalShell": True,
                    "allowNetwork": False,
                },
                "defaultWorktreePath": str(ws_dir),
                "mcpServers": [],
            },
        )
        assert explicit_resp.status_code == status.HTTP_200_OK, explicit_resp.text
        assert explicit_resp.json()["session"]["ceoFullDelegation"] is True
        assert launch_bodies[1] == {
            "requestId": _REQUEST_ID,
            "workspaceId": _WORKSPACE_ID,
            "title": "Explicit Full Delegation",
            "prompt": "Run full delegated arbitration",
            "teamIds": [_TEAM_A_ID, _TEAM_B_ID],
            "ceoFullDelegation": True,
            "maxPeerRejectionRounds": 3,
            "permissions": {
                "allowWorkspaceWrite": True,
                "allowLocalShell": True,
                "allowNetwork": False,
            },
            "defaultWorktreePath": str(ws_dir),
        }

        next_ceo_delegation = False
        empty_teams_resp = client.post(
            f"{_PUBLIC_BASE}/launch",
            json={
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "CEO autonomous mode with explicit empty teamIds",
                "teamIds": [],
                "mcpServers": [],
            },
        )
        assert empty_teams_resp.status_code == status.HTTP_200_OK, empty_teams_resp.text
        assert launch_bodies[2]["teamIds"] == []
        assert launch_bodies[2]["ceoFullDelegation"] is False
        assert "mcpServers" not in launch_bodies[2]

        next_status = status.HTTP_201_CREATED
        candidate_intent = _candidate_intent_payload()
        candidate_resp = client.post(
            f"{_PUBLIC_BASE}/launch",
            json={
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Run one exact Forge-backed author candidate",
                "teamIds": [_TEAM_A_ID],
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [candidate_intent],
            },
        )
        assert candidate_resp.status_code == status.HTTP_201_CREATED, candidate_resp.text
        assert launch_bodies[3] == {
            "requestId": _REQUEST_ID,
            "workspaceId": _WORKSPACE_ID,
            "prompt": "Run one exact Forge-backed author candidate",
            "teamIds": [_TEAM_A_ID],
            "ceoFullDelegation": False,
            "permissions": {
                "allowWorkspaceWrite": False,
                "allowLocalShell": False,
                "allowNetwork": False,
            },
            "mcpServers": [],
            "candidateIntents": [candidate_intent],
        }


def test_organization_collab_list_inspect_and_error_passthrough() -> None:
    list_reply: dict[str, JsonValue] = {
        "sessions": [
            _session_payload(
                state="HUMAN_REVIEW",
                human_review_reason="Peer rejection budget exhausted",
                owner_inbox_item_id=_INBOX_ITEM_ID,
            )
        ]
    }
    inspect_reply = _inspection_payload()
    conflict_error: dict[str, JsonValue] = {
        "code": "COLLAB_IDEMPOTENCY_CONFLICT",
        "message": "requestId already used with different payload",
        "retryable": False,
    }
    routes: RouteResponseTable = {
        ("GET", _SOURCE_BASE): (200, list_reply),
        ("GET", f"{_SOURCE_BASE}/{_SESSION_ID}"): (200, inspect_reply),
        ("POST", f"{_SOURCE_BASE}/launch"): (409, conflict_error),
    }
    captured: list[tuple[str, str, str]] = []

    def on_match(request: httpx.Request) -> None:
        captured.append((request.method, request.url.path, request.url.query.decode("utf-8")))

    with (
        GatewayTestClientBuilder()
        .with_route_table(routes, on_match=on_match)
        .build_client() as client
    ):
        list_resp = client.get(f"{_PUBLIC_BASE}?limit=20")
        assert list_resp.status_code == status.HTTP_200_OK, list_resp.text
        assert list_resp.json() == list_reply

        inspect_resp = client.get(f"{_PUBLIC_BASE}/{_SESSION_ID}")
        assert inspect_resp.status_code == status.HTTP_200_OK, inspect_resp.text
        assert inspect_resp.json() == inspect_reply

        conflict_resp = client.post(
            f"{_PUBLIC_BASE}/launch",
            json={
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Different prompt",
                "mcpServers": [],
            },
        )
        assert conflict_resp.status_code == status.HTTP_409_CONFLICT
        assert conflict_resp.json() == conflict_error

    assert captured == [
        ("GET", _SOURCE_BASE, "limit=20"),
        ("GET", f"{_SOURCE_BASE}/{_SESSION_ID}", ""),
        ("POST", f"{_SOURCE_BASE}/launch", ""),
    ]


def test_organization_collab_rejects_invalid_inputs_and_upstream_scope_escapes() -> None:
    invalid_requests: dict[str, tuple[str, str, JsonValue | None]] = {
        "blank_prompt": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {"requestId": _REQUEST_ID, "workspaceId": _WORKSPACE_ID, "prompt": "   "},
        ),
        "blank_title": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "title": "   ",
                "prompt": "Valid",
            },
        ),
        "duplicate_team_ids": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Valid",
                "teamIds": [_TEAM_A_ID, _TEAM_A_ID],
            },
        ),
        "candidate_requires_explicit_team_selection": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate without explicit teams",
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [_candidate_intent_payload()],
            },
        ),
        "candidate_requires_positive_agent_instance_revision": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate with invalid AgentInstance revision",
                "teamIds": [_TEAM_A_ID],
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [_candidate_intent_payload() | {"expectedAgentRevision": 0}],
            },
        ),
        "candidate_rejects_write_permission": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate with broad permission",
                "teamIds": [_TEAM_A_ID],
                "permissions": {
                    "allowWorkspaceWrite": True,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [_candidate_intent_payload()],
            },
        ),
        "candidate_requires_empty_mcp_override": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate without explicit MCP policy",
                "teamIds": [_TEAM_A_ID],
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "candidateIntents": [_candidate_intent_payload()],
            },
        ),
        "candidate_paths_exceed_64_kib": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate path budget",
                "teamIds": [_TEAM_A_ID],
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [_candidate_intent_payload(allowed_paths=["p" * 1_025] * 64)],
            },
        ),
        "candidate_request_exceeds_128_kib": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Candidate total request budget",
                "teamIds": [_TEAM_A_ID, _TEAM_B_ID, _TEAM_C_ID, _TEAM_D_ID],
                "permissions": {
                    "allowWorkspaceWrite": False,
                    "allowLocalShell": False,
                    "allowNetwork": False,
                },
                "mcpServers": [],
                "candidateIntents": [
                    _candidate_intent_payload(team_id=team_id, allowed_paths=["p" * 2_000] * 21)
                    for team_id in (_TEAM_A_ID, _TEAM_B_ID, _TEAM_C_ID, _TEAM_D_ID)
                ],
            },
        ),
        "rejection_rounds_above_4": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Valid",
                "maxPeerRejectionRounds": 5,
            },
        ),
        "non_bool_ceo_full_delegation": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Valid",
                "ceoFullDelegation": "true",
            },
        ),
        "unknown_launch_field": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            {
                "requestId": _REQUEST_ID,
                "workspaceId": _WORKSPACE_ID,
                "prompt": "Valid",
                "unexpected": True,
            },
        ),
        "list_limit_zero": ("GET", f"{_PUBLIC_BASE}?limit=0", None),
        "list_duplicate_limit": ("GET", f"{_PUBLIC_BASE}?limit=5&limit=10", None),
        "list_unknown_query": ("GET", f"{_PUBLIC_BASE}?unknown=1", None),
        "nil_session_uuid": (
            "GET",
            f"{_PUBLIC_BASE}/00000000-0000-0000-0000-000000000000",
            None,
        ),
    }

    captured_bad: list[httpx.Request] = []

    def bad_handler(request: httpx.Request) -> httpx.Response:
        captured_bad.append(request)
        return httpx.Response(200, json={}, request=request)

    with GatewayTestClientBuilder().with_handler(bad_handler).build_client() as client:
        for case_name, (method, path, body) in invalid_requests.items():
            resp = client.request(method, path, json=body)
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                case_name,
                resp.text,
            )
    assert captured_bad == []

    upstream_escape_cases: dict[str, tuple[str, str, JsonValue]] = {
        "launch_wrong_organization": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            _inspection_payload(organization_id=_OTHER_ORGANIZATION_ID),
        ),
        "launch_wrong_workspace": (
            "POST",
            f"{_PUBLIC_BASE}/launch",
            _inspection_payload(workspace_id=_OTHER_WORKSPACE_ID),
        ),
        "inspect_wrong_session": (
            "GET",
            f"{_PUBLIC_BASE}/{_SESSION_ID}",
            _inspection_payload(collab_session_id=_OTHER_SESSION_ID),
        ),
        "inspect_packet_session_mismatch": (
            "GET",
            f"{_PUBLIC_BASE}/{_SESSION_ID}",
            _inspection_payload(packet_session_id=_OTHER_SESSION_ID),
        ),
        "inspect_inverted_timestamps": (
            "GET",
            f"{_PUBLIC_BASE}/{_SESSION_ID}",
            _inspection_payload(updated_at_ms=1_699_999_999_000),
        ),
        "list_exceeds_limit": (
            "GET",
            f"{_PUBLIC_BASE}?limit=1",
            {
                "sessions": [
                    _session_payload(collab_session_id=_SESSION_ID),
                    _session_payload(collab_session_id=_OTHER_SESSION_ID),
                ]
            },
        ),
    }

    for case_name, (method, path, upstream_body) in upstream_escape_cases.items():
        source_path = (
            f"{_SOURCE_BASE}/launch"
            if method == "POST"
            else (f"{_SOURCE_BASE}/{_SESSION_ID}" if f"/{_SESSION_ID}" in path else _SOURCE_BASE)
        )
        source_status = 201 if method == "POST" else 200
        routes: RouteResponseTable = {(method, source_path): (source_status, upstream_body)}
        with GatewayTestClientBuilder().with_route_table(routes).build_client() as client:
            if method == "POST":
                resp = client.post(
                    path,
                    json={
                        "requestId": _REQUEST_ID,
                        "workspaceId": _WORKSPACE_ID,
                        "prompt": "Valid",
                        "mcpServers": [],
                    },
                )
            else:
                resp = client.get(path)
            assert resp.status_code == status.HTTP_502_BAD_GATEWAY, (case_name, resp.text)
            assert resp.json()["code"] == "orchestration_invalid_payload", case_name
