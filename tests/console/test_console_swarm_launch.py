"""Builder-based contract tests for the Console Swarm launch preflight BFF."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from fastapi import status
from fastapi.testclient import TestClient

from app.console.application.swarm.console_swarm_context_app import expected_forge_locator
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.shared.types.base_types import JsonObject, JsonValue
from tests.orchestration.test_swarm_runs import channel_payload, member_payload, run_payload
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_OTHER_WORKSPACE_ID = "00000000-0000-0000-0000-000000000099"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_RUN_ID = "00000000-0000-0000-0000-000000000002"
_CHANNEL_ID = "00000000-0000-0000-0000-000000000003"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_LEASE_ID = "00000000-0000-0000-0000-000000000011"
_ACTIVITY_ID = "00000000-0000-0000-0000-000000000012"
_FORGE_SESSION_ID = "00000000-0000-0000-0000-000000000013"
_PARTICIPANT_ID = "00000000-0000-0000-0000-000000000014"
_GOAL_ID = "00000000-0000-0000-0000-000000000020"
_DAG_REV_ID = "00000000-0000-0000-0000-000000000021"
_ACTIVE_NODE_ID = "00000000-0000-0000-0000-000000000022"
_DONE_NODE_ID = "00000000-0000-0000-0000-000000000023"
_VALID_DIGEST = "a" * 64

_LAUNCH_ENDPOINT = f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/swarms/launch"


def _forge_scope_dict(
    *, workspace_id: str = _WORKSPACE_ID, workspace_revision: int = 2
) -> JsonObject:
    """Build a valid revision-pinned ForgeWorkspaceScope payload."""
    result: JsonObject = {
        "workspace_id": workspace_id,
        "workspace_revision": workspace_revision,
        "locator": {
            "location_id": _LOCATION_ID,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    return result


def _locator_for(*, workspace_revision: int = 2) -> str:
    """Compute canonical hf1 locator matching _forge_scope_dict."""
    scope = ForgeWorkspaceScope.model_validate(
        _forge_scope_dict(workspace_revision=workspace_revision)
    )
    return expected_forge_locator(scope=scope)


def _cli_tool_entry(
    *,
    tool: str,
    executable_valid: bool = True,
    login_state: str = "logged_in",
) -> JsonObject:
    """Build one CliToolStatus entry matching Runner GET /v1/cli/settings."""
    return {
        "tool": tool,
        "display_name": tool,
        "configured_path": None,
        "effective_path": f"/usr/local/bin/{tool}" if executable_valid else None,
        "source": "path" if executable_valid else "not_found",
        "detected_candidates": [f"/usr/local/bin/{tool}"] if executable_valid else [],
        "executable_valid": executable_valid,
        "version": "1.0.0" if executable_valid else None,
        "login_state": login_state,
        "login_detail": "ok" if login_state == "logged_in" else "logged out",
        "json_stream_mode": "stream-json",
        "notes": [],
    }


@dataclass
class _SwarmLaunchMockState:
    """Mutable upstream state shared by the mock transport builder."""

    forge_workspace_revision: int = 2
    orchestration_scope_registered: bool = True
    orchestration_scope_active: bool = True
    orchestration_scope_revision: int = 3
    live_foreign_lease: bool = False
    pinned_lease_active: bool = True
    pinned_lease_expired: bool = False
    dag_found: bool = True
    dag_node_lifecycle: str = "active"
    codex_valid: bool = True
    codex_login: str = "logged_in"
    claude_valid: bool = True
    claude_login: str = "logged_in"
    agy_valid: bool = True
    agy_login: str = "logged_in"
    replayed: bool = False
    launch_error: tuple[int, JsonObject] | None = None
    registered_scope_bodies: list[JsonObject] = field(default_factory=list)
    launch_bodies: list[JsonObject] = field(default_factory=list)
    forge_ops: list[str] = field(default_factory=list)


def _build_launch_client(*, state: _SwarmLaunchMockState) -> TestClient:
    """Create an isolated Gateway TestClient wired with deterministic Forge/Orchestration/Runner mocks."""
    locator = _locator_for(workspace_revision=state.forge_workspace_revision)

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            op = str(cmd["op"])
            req_id = str(cmd["request_id"])
            state.forge_ops.append(op)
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
            if op == "workspace.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "workspace_id": _WORKSPACE_ID,
                                    "display_name": "repo",
                                    "workspace_revision": state.forge_workspace_revision,
                                    "locator": locator,
                                }
                            ]
                        },
                    },
                )
            if op == "activity.list":
                activities: list[JsonValue] = []
                if state.live_foreign_lease:
                    activities.append(
                        {
                            "activity_id": _ACTIVITY_ID,
                            "workspace_id": _WORKSPACE_ID,
                            "state": "open",
                            "liveness": "live",
                            "revision": 1,
                            "created_at_ms": now_ms - 5_000,
                            "updated_at_ms": now_ms,
                            "lease_owner_id": "00000000-0000-0000-0000-000000000055",
                            "lease_until_ms": now_ms + 60_000,
                            "lease_revision": 1,
                        }
                    )
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "scope": {
                                "workspace_id": _WORKSPACE_ID,
                                "workspace_revision": state.forge_workspace_revision,
                                "locator": locator,
                            },
                            "activities": activities,
                        },
                    },
                )
            if op == "writer_lease.get":
                if not state.pinned_lease_active:
                    return httpx.Response(
                        status.HTTP_200_OK,
                        json={
                            "forge_api": 1,
                            "request_id": req_id,
                            "ok": True,
                            "result": {"found": False},
                        },
                    )
                lease_until = now_ms - 1_000 if state.pinned_lease_expired else now_ms + 60_000
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "found": True,
                            "scope": _forge_scope_dict(
                                workspace_revision=state.forge_workspace_revision
                            ),
                            "writer_lease_id": _LEASE_ID,
                            "workspace_id": _WORKSPACE_ID,
                            "activity_id": _ACTIVITY_ID,
                            "owner_activity_id": _ACTIVITY_ID,
                            "agent_id": "00000000-0000-0000-0000-000000000033",
                            "session_id": _FORGE_SESSION_ID,
                            "owner_session_id": _FORGE_SESSION_ID,
                            "revision": 2,
                            "state": "active",
                            "observed_at_ms": now_ms - 2_000,
                            "status": "active",
                            "blocking_reason": None,
                            "recovery_action": "none",
                            "acquired_at_ms": now_ms - 10_000,
                            "updated_at_ms": now_ms - 2_000,
                            "lease_until_ms": lease_until,
                            "scopes": [],
                            "total_scope_count": 0,
                            "scope_offset": 0,
                            "next_scope_offset": None,
                            "scope_page_limit": 100,
                        },
                    },
                )
            if op == "dag.read_current":
                if not state.dag_found:
                    return httpx.Response(
                        status.HTTP_200_OK,
                        json={
                            "forge_api": 1,
                            "request_id": req_id,
                            "ok": True,
                            "result": {"found": False},
                        },
                    )
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "found": True,
                            "goal_id": _GOAL_ID,
                            "revision_id": _DAG_REV_ID,
                            "base_goal_revision": 1,
                            "dag_revision": 4,
                            "parent_revision": 3,
                            "created_at_ms": now_ms,
                            "head_revision": 4,
                            "head_updated_at_ms": now_ms,
                            "node_count": 2,
                            "nodes": [
                                {
                                    "node_id": _DONE_NODE_ID,
                                    "ordinal": 1,
                                    "title": "Done node",
                                    "objective": "Completed",
                                    "acceptance": [],
                                    "lifecycle": "completed",
                                    "lifecycle_reason": None,
                                    "status": "completed",
                                    "waiting_on": [],
                                    "revision": 1,
                                    "evidence_count": 1,
                                    "created_at_ms": now_ms,
                                    "updated_at_ms": now_ms,
                                },
                                {
                                    "node_id": _ACTIVE_NODE_ID,
                                    "ordinal": 2,
                                    "title": "Active node",
                                    "objective": "Implement slice",
                                    "acceptance": ["tests pass"],
                                    "lifecycle": state.dag_node_lifecycle,
                                    "lifecycle_reason": None,
                                    "status": "ready",
                                    "waiting_on": [],
                                    "revision": 1,
                                    "evidence_count": 0,
                                    "created_at_ms": now_ms,
                                    "updated_at_ms": now_ms,
                                },
                            ],
                            "edges": [],
                            "lineage": [],
                        },
                    },
                )

        if request.method == "GET" and path == f"/internal/v1/workspaces/{_WORKSPACE_ID}/scopes":
            scope_entry: JsonValue = (
                {
                    "workspaceId": _WORKSPACE_ID,
                    "locationId": _LOCATION_ID,
                    "locationRevision": 1,
                    "workspaceRevision": state.forge_workspace_revision,
                    "locator": locator,
                    "active": state.orchestration_scope_active,
                    "revision": state.orchestration_scope_revision,
                    "generation": 1,
                    "updatedAtMs": now_ms,
                    "replayed": False,
                }
                if state.orchestration_scope_registered
                else None
            )
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _WORKSPACE_ID, "scope": scope_entry},
            )

        if request.method == "POST" and path == "/internal/v1/workspaces/scopes":
            reg_body: JsonObject = json.loads(request.content.decode("utf-8"))
            state.registered_scope_bodies.append(reg_body)
            state.orchestration_scope_registered = True
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _WORKSPACE_ID,
                    "locationId": _LOCATION_ID,
                    "locationRevision": 1,
                    "workspaceRevision": state.forge_workspace_revision,
                    "locator": locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": now_ms,
                    "replayed": False,
                },
            )

        if request.method == "PUT" and path == "/v1/cli/config":
            return httpx.Response(status.HTTP_200_OK, json={})
        if request.method == "GET" and path == "/v1/cli/settings":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "tools": [
                        _cli_tool_entry(
                            tool="codex",
                            executable_valid=state.codex_valid,
                            login_state=state.codex_login,
                        ),
                        _cli_tool_entry(
                            tool="agy",
                            executable_valid=state.agy_valid,
                            login_state=state.agy_login,
                        ),
                        _cli_tool_entry(
                            tool="claude",
                            executable_valid=state.claude_valid,
                            login_state=state.claude_login,
                        ),
                    ],
                    "detected_at_ms": now_ms,
                },
            )
        if request.method == "PUT" and path == "/internal/v1/cli-config":
            return httpx.Response(status.HTTP_200_OK, json={})
        if request.method == "GET" and path == "/internal/v1/cli-config":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "codexBinary": "/usr/local/bin/codex",
                    "agyBinary": "/usr/local/bin/agy",
                    "claudeBinary": "/usr/local/bin/claude",
                    "jsonStream": True,
                },
            )

        if request.method == "POST" and path == f"/v1/workspaces/{_WORKSPACE_ID}/swarms/launch":
            launch_body: JsonObject = json.loads(request.content.decode("utf-8"))
            state.launch_bodies.append(launch_body)
            if state.launch_error is not None:
                err_status, err_payload = state.launch_error
                return httpx.Response(err_status, json=err_payload)
            return httpx.Response(
                status.HTTP_200_OK if state.replayed else status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=_WORKSPACE_ID,
                        swarm_run_id=_RUN_ID,
                        replayed=state.replayed,
                    ),
                    "mainChannel": channel_payload(
                        channel_id=_CHANNEL_ID,
                        swarm_run_id=_RUN_ID,
                        workspace_id=_WORKSPACE_ID,
                        name="main",
                    ),
                    "members": [
                        member_payload(
                            swarm_run_id=_RUN_ID,
                            workspace_id=_WORKSPACE_ID,
                            roster_name="coordinator",
                        )
                    ],
                    "driverStatus": "RUNNING",
                    "replayed": state.replayed,
                },
            )

        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    return GatewayTestClientBuilder().with_handler(handler).build_client()


def _base_launch_payload() -> JsonObject:
    """Build a minimal valid ConsoleLaunchSwarmRequest payload."""
    return {
        "requestId": _REQUEST_ID,
        "prompt": "Implement Pillar 5 preflight cleanly",
        "scope": _forge_scope_dict(),
        "count": 2,
        "provider": "codex",
        "modelId": "gpt-6-astra",
        "effect": "high",
    }


def test_console_swarm_launch_happy_path_auto_registers_scope_maps_slots_and_replays_200() -> None:
    """Verify 201 launch, deterministic UUIDv5 sub-IDs, slot role mapping, and 200 replay."""
    state = _SwarmLaunchMockState(orchestration_scope_registered=False)
    payload: JsonObject = {
        **_base_launch_payload(),
        "approvalMode": "approve_for_me",
        "workspaceHostPath": "/workspaces/repo-main",
        "excludedModelIds": ["retired-model"],
        "agentSlots": [
            {
                "role": "LEADER_CANDIDATE",
                "rosterName": "lead-a",
                "provider": "codex",
                "modelId": "gpt-6-astra",
                "effect": "high",
                "objective": "Lead synthesis",
                "allowSubagents": False,
                "writeFiles": None,
            },
            {
                "role": "LEADER_CANDIDATE",
                "rosterName": "worker-b",
                "provider": "claude",
                "modelId": "claude-sonnet-5-5",
                "effect": "medium",
                "objective": "Implement slice",
                "allowSubagents": True,
                "writeFiles": ["app/service.py"],
            },
        ],
    }

    with _build_launch_client(state=state) as client:
        resp = client.post(_LAUNCH_ENDPOINT, json=payload)
        assert resp.status_code == status.HTTP_201_CREATED, resp.text
        body = resp.json()
        assert body["replayed"] is False
        assert body["driverStatus"] == "RUNNING"
        assert body["registeredScope"] == {
            "workspaceId": _WORKSPACE_ID,
            "locationId": _LOCATION_ID,
            "locationRevision": 1,
            "workspaceRevision": 2,
            "locator": _locator_for(workspace_revision=2),
        }

        expected_scope_req_id = str(
            uuid5(NAMESPACE_URL, f"console-swarm-scope:{UUID(_REQUEST_ID)}")
        )
        expected_participant_id = str(
            uuid5(NAMESPACE_URL, f"console-swarm-participant:{UUID(_REQUEST_ID)}")
        )
        assert len(state.registered_scope_bodies) == 1
        assert state.registered_scope_bodies[0]["requestId"] == expected_scope_req_id

        assert len(state.launch_bodies) == 1
        forwarded = state.launch_bodies[0]
        assert forwarded["requestId"] == _REQUEST_ID
        assert "title" not in forwarded
        assert forwarded["executionStyle"] == "MANUAL_ROSTER"
        assert forwarded["count"] == 2
        assert forwarded["approvalMode"] == "workspace-write"
        assert forwarded["permissions"] == {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        }
        assert forwarded["participantId"] == expected_participant_id
        assert "forgeSessionId" not in forwarded
        assert forwarded["defaultWorktreePath"] == "/workspaces/repo-main"
        assert forwarded["excludedModels"] == ["retired-model"]
        assert forwarded["agentSlots"] == [
            {
                "role": "COORDINATOR",
                "provider": "codex",
                "modelId": "gpt-6-astra",
                "effect": "high",
                "allowSubagents": False,
                "objective": "Lead synthesis",
            },
            {
                "role": "WORKER",
                "provider": "claude",
                "modelId": "claude-sonnet-5-5",
                "effect": "medium",
                "allowSubagents": True,
                "objective": "Implement slice",
                "writeFiles": ["app/service.py"],
            },
        ]

        # Idempotent replay returns HTTP 200 OK.
        state.replayed = True
        replay_resp = client.post(_LAUNCH_ENDPOINT, json=payload)
        assert replay_resp.status_code == status.HTTP_200_OK, replay_resp.text
        assert replay_resp.json()["replayed"] is True


def test_console_swarm_launch_scope_lease_and_cli_preflight_rejections() -> None:
    """Verify SCOPE_STALE, LEASE_REQUIRED, LEASE_CONFLICT, CLI_PROVIDER_NOT_READY, and read-only bypass."""
    valid_registered_scope: JsonObject = {
        "workspaceId": _WORKSPACE_ID,
        "revision": 3,
        "locationId": _LOCATION_ID,
        "locationRevision": 1,
        "workspaceRevision": 2,
        "locator": _locator_for(workspace_revision=2),
        "active": True,
    }
    pinned_authority: JsonObject = {
        "writerLeaseId": _LEASE_ID,
        "expectedLeaseRevision": 2,
        "participantId": _PARTICIPANT_ID,
    }

    rejection_cases: dict[str, tuple[_SwarmLaunchMockState, JsonObject, int, str]] = {
        "workspace_scope_mismatch": (
            _SwarmLaunchMockState(),
            {
                **_base_launch_payload(),
                "scope": _forge_scope_dict(workspace_id=_OTHER_WORKSPACE_ID),
            },
            status.HTTP_400_BAD_REQUEST,
            "INVALID_WORKSPACE_SCOPE",
        ),
        "pinned_authority_inactive_client_registered_scope": (
            _SwarmLaunchMockState(),
            {
                **_base_launch_payload(),
                "authority": pinned_authority,
                "registeredScope": {**valid_registered_scope, "active": False},
            },
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "pinned_authority_missing_orchestration_scope": (
            _SwarmLaunchMockState(orchestration_scope_registered=False),
            {**_base_launch_payload(), "authority": pinned_authority},
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "stale_forge_revision": (
            _SwarmLaunchMockState(forge_workspace_revision=9),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "pinned_lease_expired": (
            _SwarmLaunchMockState(pinned_lease_expired=True),
            {
                **_base_launch_payload(),
                "authority": pinned_authority,
                "registeredScope": valid_registered_scope,
            },
            status.HTTP_409_CONFLICT,
            "LEASE_REQUIRED",
        ),
        "implicit_write_default_approval_lease_conflict": (
            _SwarmLaunchMockState(live_foreign_lease=True),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "LEASE_CONFLICT",
        ),
        "implicit_write_approve_for_me_lease_conflict": (
            _SwarmLaunchMockState(live_foreign_lease=True),
            {**_base_launch_payload(), "approvalMode": "approve_for_me"},
            status.HTTP_409_CONFLICT,
            "LEASE_CONFLICT",
        ),
        "cli_coordinator_logged_out": (
            _SwarmLaunchMockState(codex_login="logged_out"),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "CLI_PROVIDER_NOT_READY",
        ),
        "cli_slot_provider_not_executable": (
            _SwarmLaunchMockState(claude_valid=False),
            {
                **_base_launch_payload(),
                "agentSlots": [
                    {
                        "role": "WORKER",
                        "rosterName": "worker-claude",
                        "provider": "claude",
                        "modelId": "claude-sonnet-5-5",
                        "effect": "high",
                    }
                ],
            },
            status.HTTP_409_CONFLICT,
            "CLI_PROVIDER_NOT_READY",
        ),
    }

    for case_id, (state, req_body, expected_status, expected_code) in rejection_cases.items():
        with _build_launch_client(state=state) as client:
            resp = client.post(_LAUNCH_ENDPOINT, json=req_body)
        assert resp.status_code == expected_status, (case_id, resp.text)
        err = resp.json()
        assert err["code"] == expected_code, (case_id, err)
        assert state.launch_bodies == [], (case_id, "must fail before calling Orchestration launch")
        if expected_code == "CLI_PROVIDER_NOT_READY":
            expected_prov = "codex" if "coordinator" in case_id else "claude"
            assert expected_prov in err["message"], (case_id, err)

    # Read-only mode skips foreign lease conflict check and forwards read-only permissions.
    ro_state = _SwarmLaunchMockState(live_foreign_lease=True)
    with _build_launch_client(state=ro_state) as client:
        ro_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={**_base_launch_payload(), "approvalMode": "ask_for_approval"},
        )
    assert ro_resp.status_code == status.HTTP_201_CREATED, ro_resp.text
    assert "activity.list" not in ro_state.forge_ops
    assert ro_state.launch_bodies[0]["approvalMode"] == "read-only"
    assert ro_state.launch_bodies[0]["permissions"] == {
        "allowWorkspaceWrite": False,
        "allowLocalShell": False,
        "allowNetwork": False,
    }

    # Explicit pinned authority forwards verified forgeSessionId and participantId.
    pinned_state = _SwarmLaunchMockState()
    with _build_launch_client(state=pinned_state) as client:
        pinned_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "authority": pinned_authority,
                "registeredScope": valid_registered_scope,
            },
        )
    assert pinned_resp.status_code == status.HTTP_201_CREATED, pinned_resp.text
    assert pinned_state.launch_bodies[0]["forgeSessionId"] == _FORGE_SESSION_ID
    assert pinned_state.launch_bodies[0]["participantId"] == _PARTICIPANT_ID


def test_console_swarm_launch_dag_target_fail_closed_and_upstream_error_passthrough() -> None:
    """Verify INVALID_MANIFEST_DIGEST, DAG_NODE_NOT_ACTIVE, DAG_NODE_HYBRID, and upstream errors."""
    dag_reject_cases: dict[str, tuple[_SwarmLaunchMockState, JsonObject, int, str]] = {
        "missing_manifest_digest": (
            _SwarmLaunchMockState(),
            {**_base_launch_payload(), "dagTarget": {"goalId": _GOAL_ID}},
            status.HTTP_400_BAD_REQUEST,
            "INVALID_MANIFEST_DIGEST",
        ),
        "all_zero_manifest_digest": (
            _SwarmLaunchMockState(),
            {
                **_base_launch_payload(),
                "dagTarget": {
                    "goalId": _GOAL_ID,
                    "declaredWriteManifestBlake3Hex": "0" * 64,
                },
            },
            status.HTTP_400_BAD_REQUEST,
            "INVALID_MANIFEST_DIGEST",
        ),
        "missing_dag_revision": (
            _SwarmLaunchMockState(dag_found=False),
            {
                **_base_launch_payload(),
                "dagTarget": {
                    "goalId": _GOAL_ID,
                    "declaredWriteManifestBlake3Hex": _VALID_DIGEST,
                },
            },
            status.HTTP_409_CONFLICT,
            "DAG_NODE_NOT_ACTIVE",
        ),
        "target_node_not_active": (
            _SwarmLaunchMockState(),
            {
                **_base_launch_payload(),
                "dagTarget": {
                    "goalId": _GOAL_ID,
                    "nodeId": _DONE_NODE_ID,
                    "declaredWriteManifestBlake3Hex": _VALID_DIGEST,
                },
            },
            status.HTTP_409_CONFLICT,
            "DAG_NODE_NOT_ACTIVE",
        ),
    }

    for case_id, (state, req_body, expected_status, expected_code) in dag_reject_cases.items():
        with _build_launch_client(state=state) as client:
            resp = client.post(_LAUNCH_ENDPOINT, json=req_body)
        assert resp.status_code == expected_status, (case_id, resp.text)
        assert resp.json()["code"] == expected_code, (case_id, resp.text)
        assert state.launch_bodies == [], case_id

    # Valid dagTarget resolves first active node and real dagRevision into DAG_NODE_HYBRID.
    hybrid_state = _SwarmLaunchMockState()
    with _build_launch_client(state=hybrid_state) as client:
        hybrid_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "dagTarget": {
                    "goalId": _GOAL_ID,
                    "declaredWriteManifestBlake3Hex": _VALID_DIGEST,
                },
            },
        )
    assert hybrid_resp.status_code == status.HTTP_201_CREATED, hybrid_resp.text
    assert hybrid_state.launch_bodies[0]["mode"] == {
        "kind": "DAG_NODE_HYBRID",
        "hybridTarget": {
            "goalId": _GOAL_ID,
            "dagRevision": 4,
            "nodeId": _ACTIVE_NODE_ID,
            "declaredWriteManifestBlake3Hex": _VALID_DIGEST,
        },
    }

    # Upstream Orchestration domain rejections propagate exact status code and payload.
    upstream_cases: dict[str, tuple[int, JsonObject]] = {
        "model_excluded": (
            status.HTTP_409_CONFLICT,
            {
                "code": "MODEL_EXCLUDED",
                "message": "Coordinator model gpt-6-astra is excluded by workspace policy",
                "retryable": False,
            },
        ),
        "unsafe_write_file_path": (
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "code": "UNSAFE_WRITE_FILE_PATH",
                "message": "Slot writeFiles contains unsafe path '../secret.txt'",
                "retryable": False,
            },
        ),
    }
    for case_id, (upstream_status, upstream_body) in upstream_cases.items():
        upstream_state = _SwarmLaunchMockState(launch_error=(upstream_status, upstream_body))
        with _build_launch_client(state=upstream_state) as client:
            resp = client.post(
                _LAUNCH_ENDPOINT,
                json={
                    **_base_launch_payload(),
                    "agentSlots": [
                        {
                            "role": "WORKER",
                            "provider": "codex",
                            "modelId": "gpt-6-astra",
                            "effect": "high",
                            "writeFiles": ["../secret.txt"],
                        }
                    ],
                },
            )
        assert resp.status_code == upstream_status, (case_id, resp.text)
        assert resp.json() == upstream_body, (case_id, resp.text)
