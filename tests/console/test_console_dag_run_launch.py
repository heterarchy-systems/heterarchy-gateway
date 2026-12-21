"""Builder-based contract tests for the Console DAG-run launch preflight BFF."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from fastapi import status
from fastapi.testclient import TestClient

from app.console.application.dag_run.console_dag_run_context_app import expected_forge_locator
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.shared.types.base_types import JsonObject, JsonValue
from tests.orchestration.test_dag_run_driver import invalid_acceptance_criteria_cases
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_OTHER_WORKSPACE_ID = "00000000-0000-0000-0000-000000000099"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_RUN_ID = "00000000-0000-0000-0000-000000000002"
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

_LAUNCH_ENDPOINT = f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/launch"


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
class _DagRunLaunchMockState:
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
    fresh_status: int = status.HTTP_201_CREATED
    forge_root_path_base64: str = "L3RtcC9yZXBv"
    run_state: str = "ACTIVE"
    run_execution_plan: str = "GRAPH"
    run_staffing_policy: str = "AUTO"
    launch_error: tuple[int, JsonObject] | None = None
    registered_scope_bodies: list[JsonObject] = field(default_factory=list)
    launch_bodies: list[JsonObject] = field(default_factory=list)
    forge_ops: list[str] = field(default_factory=list)


def _build_launch_client(*, state: _DagRunLaunchMockState) -> TestClient:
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
                        "result": {"entries": []},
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
                                        "workspace_revision": state.forge_workspace_revision,
                                        "location_id": _LOCATION_ID,
                                        "root_path_base64": state.forge_root_path_base64,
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
            runner_config: JsonObject = json.loads(request.content.decode("utf-8"))
            return httpx.Response(status.HTTP_200_OK, json=runner_config)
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

        if request.method == "POST" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/launch":
            launch_body: JsonObject = json.loads(request.content.decode("utf-8"))
            state.launch_bodies.append(launch_body)
            if state.launch_error is not None:
                err_status, err_payload = state.launch_error
                return httpx.Response(err_status, json=err_payload)
            launched_run = run_payload(
                workspace_id=_WORKSPACE_ID,
                dag_run_id=_RUN_ID,
                replayed=state.replayed,
                state=state.run_state,
                execution_plan=state.run_execution_plan,
                staffing_policy=state.run_staffing_policy,
            )
            return httpx.Response(
                status.HTTP_200_OK if state.replayed else state.fresh_status,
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
                    "replayed": state.replayed,
                },
            )

        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    return (
        GatewayTestClientBuilder()
        .with_handler(handler)
        .with_runner_config_handler(handler)
        .build_client()
    )


def _base_launch_payload() -> JsonObject:
    """Build a minimal valid ConsoleLaunchDagRunRequest payload."""
    return {
        "requestId": _REQUEST_ID,
        "prompt": "Implement Pillar 5 preflight cleanly",
        "scope": _forge_scope_dict(),
        "count": 2,
        "provider": "codex",
        "modelId": "gpt-6-astra",
        "effect": "high",
    }


def test_console_dag_run_launch_happy_path_auto_registers_scope_maps_slots_and_replays_200() -> (
    None
):
    """Verify 201/202 launch, deterministic UUIDv5 sub-IDs, slot role mapping, and 200 replay."""
    state = _DagRunLaunchMockState(
        orchestration_scope_registered=False,
        run_staffing_policy="MANUAL",
    )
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
        assert "mainChannel" not in body
        assert body["registeredScope"] == {
            "workspaceId": _WORKSPACE_ID,
            "locationId": _LOCATION_ID,
            "locationRevision": 1,
            "workspaceRevision": 2,
            "locator": _locator_for(workspace_revision=2),
        }

        expected_scope_req_id = str(
            uuid5(NAMESPACE_URL, f"console-dag-run-scope:{UUID(_REQUEST_ID)}")
        )
        expected_participant_id = str(
            uuid5(NAMESPACE_URL, f"console-dag-run-participant:{UUID(_REQUEST_ID)}")
        )
        assert len(state.registered_scope_bodies) == 1
        assert state.registered_scope_bodies[0]["requestId"] == expected_scope_req_id

        assert len(state.launch_bodies) == 1
        forwarded = state.launch_bodies[0]
        assert "scopedSource" not in forwarded
        assert forwarded["requestId"] == _REQUEST_ID
        assert "title" not in forwarded
        assert "mode" not in forwarded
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
        assert "acceptanceCriteria" not in forwarded
        assert "captureBaseline" not in forwarded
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

        # Fresh launch with 202 Accepted is preserved verbatim.
        state.fresh_status = status.HTTP_202_ACCEPTED
        accepted_resp = client.post(_LAUNCH_ENDPOINT, json=payload)
        assert accepted_resp.status_code == status.HTTP_202_ACCEPTED, accepted_resp.text

        # Idempotent replay returns HTTP 200 OK.
        state.replayed = True
        replay_resp = client.post(_LAUNCH_ENDPOINT, json=payload)
        assert replay_resp.status_code == status.HTTP_200_OK, replay_resp.text
        assert replay_resp.json()["replayed"] is True


def test_console_dag_run_launch_scope_lease_and_cli_preflight_rejections() -> None:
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

    rejection_cases: dict[str, tuple[_DagRunLaunchMockState, JsonObject, int, str]] = {
        "workspace_scope_mismatch": (
            _DagRunLaunchMockState(),
            {
                **_base_launch_payload(),
                "scope": _forge_scope_dict(workspace_id=_OTHER_WORKSPACE_ID),
            },
            status.HTTP_400_BAD_REQUEST,
            "INVALID_WORKSPACE_SCOPE",
        ),
        "pinned_authority_inactive_client_registered_scope": (
            _DagRunLaunchMockState(),
            {
                **_base_launch_payload(),
                "authority": pinned_authority,
                "registeredScope": {**valid_registered_scope, "active": False},
            },
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "pinned_authority_missing_orchestration_scope": (
            _DagRunLaunchMockState(orchestration_scope_registered=False),
            {**_base_launch_payload(), "authority": pinned_authority},
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "stale_forge_revision": (
            _DagRunLaunchMockState(forge_workspace_revision=9),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "SCOPE_STALE",
        ),
        "pinned_lease_expired": (
            _DagRunLaunchMockState(pinned_lease_expired=True),
            {
                **_base_launch_payload(),
                "authority": pinned_authority,
                "registeredScope": valid_registered_scope,
            },
            status.HTTP_409_CONFLICT,
            "LEASE_REQUIRED",
        ),
        "implicit_write_default_approval_lease_conflict": (
            _DagRunLaunchMockState(live_foreign_lease=True),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "LEASE_CONFLICT",
        ),
        "implicit_write_approve_for_me_lease_conflict": (
            _DagRunLaunchMockState(live_foreign_lease=True),
            {**_base_launch_payload(), "approvalMode": "approve_for_me"},
            status.HTTP_409_CONFLICT,
            "LEASE_CONFLICT",
        ),
        "cli_coordinator_logged_out": (
            _DagRunLaunchMockState(codex_login="logged_out"),
            _base_launch_payload(),
            status.HTTP_409_CONFLICT,
            "CLI_PROVIDER_NOT_READY",
        ),
        "cli_slot_provider_not_executable": (
            _DagRunLaunchMockState(claude_valid=False),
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

    ro_state = _DagRunLaunchMockState(live_foreign_lease=True)
    with _build_launch_client(state=ro_state) as client:
        ro_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={**_base_launch_payload(), "approvalMode": "ask_for_approval"},
        )
    assert ro_resp.status_code == status.HTTP_201_CREATED, ro_resp.text
    assert "activity.list" not in ro_state.forge_ops
    assert "workspace.inventory" in ro_state.forge_ops
    assert "workspace.list" not in ro_state.forge_ops
    assert ro_state.launch_bodies[0]["approvalMode"] == "read-only"
    assert ro_state.launch_bodies[0]["permissions"] == {
        "allowWorkspaceWrite": False,
        "allowLocalShell": False,
        "allowNetwork": False,
    }

    pinned_state = _DagRunLaunchMockState()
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


def test_console_dag_run_launch_dag_target_fail_closed_and_upstream_error_passthrough() -> None:
    """Verify INVALID_MANIFEST_DIGEST, DAG_NODE_NOT_ACTIVE, clean GRAPH launch, and upstream errors."""
    dag_reject_cases: dict[str, tuple[_DagRunLaunchMockState, JsonObject, int, str]] = {
        "missing_manifest_digest": (
            _DagRunLaunchMockState(),
            {**_base_launch_payload(), "dagTarget": {"goalId": _GOAL_ID}},
            status.HTTP_400_BAD_REQUEST,
            "INVALID_MANIFEST_DIGEST",
        ),
        "all_zero_manifest_digest": (
            _DagRunLaunchMockState(),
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
            _DagRunLaunchMockState(dag_found=False),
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
            _DagRunLaunchMockState(),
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

    verified_target_state = _DagRunLaunchMockState()
    with _build_launch_client(state=verified_target_state) as client:
        target_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "dagTarget": {
                    "goalId": _GOAL_ID,
                    "declaredWriteManifestBlake3Hex": _VALID_DIGEST,
                },
            },
        )
    assert target_resp.status_code == status.HTTP_201_CREATED, target_resp.text
    assert "dag.read_current" in verified_target_state.forge_ops
    assert "mode" not in verified_target_state.launch_bodies[0]
    assert target_resp.json()["run"]["executionPlan"] == "GRAPH"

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
        upstream_state = _DagRunLaunchMockState(launch_error=(upstream_status, upstream_body))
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


def test_console_dag_run_launch_verified_worktree_resolution_and_graph_roster_sizes() -> None:
    """Allow count=1, 2, 3 on GRAPH runs and resolve authoritative Forge worktree paths."""
    verified_root_b64 = "L3dvcmtzcGFjZXMvdmVyaWZpZWQtcmVwbw"
    verified_root_path = "/workspaces/verified-repo"
    allowed_worktree_cases: dict[str, tuple[_DagRunLaunchMockState, JsonObject]] = {
        "solo_autonomous_omitted_host_path": (
            _DagRunLaunchMockState(forge_root_path_base64=verified_root_b64),
            {
                **_base_launch_payload(),
                "autonomousCoordinator": True,
                "approvalMode": "approve_for_me",
                "count": 1,
            },
        ),
        "write_autonomous_count_two": (
            _DagRunLaunchMockState(forge_root_path_base64=verified_root_b64),
            {
                **_base_launch_payload(),
                "autonomousCoordinator": True,
                "approvalMode": "approve_for_me",
                "workspaceHostPath": "   ",
                "count": 2,
            },
        ),
        "staged_dag_waves_count_two": (
            _DagRunLaunchMockState(forge_root_path_base64=verified_root_b64),
            {
                **_base_launch_payload(),
                "autonomousCoordinator": True,
                "stagedDagWaves": True,
                "approvalMode": "approve_for_me",
                "count": 2,
            },
        ),
    }
    for case_id, (state, req_body) in allowed_worktree_cases.items():
        with _build_launch_client(state=state) as client:
            resp = client.post(_LAUNCH_ENDPOINT, json=req_body)
        assert resp.status_code == status.HTTP_201_CREATED, (case_id, resp.text)
        assert len(state.launch_bodies) == 1, case_id
        assert state.launch_bodies[0]["defaultWorktreePath"] == verified_root_path, case_id
        run_body = resp.json()["run"]
        assert run_body["executionPlan"] == "GRAPH", case_id
        assert run_body["staffingPolicy"] == "AUTO", case_id


def test_console_dag_run_launch_execution_contract_forwarding_lifecycle_and_upstream_errors() -> (
    None
):
    """Verify (executionPlan, staffingPolicy) forwarding, GRAPH-only enforcement, and run states."""
    manual_slot: JsonObject = {
        "role": "WORKER",
        "rosterName": "worker-a",
        "provider": "codex",
        "modelId": "gpt-6-astra",
        "effect": "high",
    }
    forwarding_cases: dict[str, tuple[JsonObject, str, str | None, str | None]] = {
        "explicit_graph_auto": (
            {
                **_base_launch_payload(),
                "executionPlan": "GRAPH",
                "staffingPolicy": "AUTO",
                "count": 2,
            },
            "AUTONOMOUS",
            "GRAPH",
            "AUTO",
        ),
        "explicit_graph_manual": (
            {
                **_base_launch_payload(),
                "executionPlan": "GRAPH",
                "staffingPolicy": "MANUAL",
                "agentSlots": [manual_slot],
                "count": 1,
            },
            "MANUAL_ROSTER",
            "GRAPH",
            "MANUAL",
        ),
        "explicit_manual_overrides_legacy_auto": (
            {
                **_base_launch_payload(),
                "autonomousCoordinator": True,
                "executionPlan": "GRAPH",
                "staffingPolicy": "MANUAL",
                "agentSlots": [manual_slot],
                "count": 1,
            },
            "MANUAL_ROSTER",
            "GRAPH",
            "MANUAL",
        ),
        "legacy_staged_dag_omits_explicit_contract_fields": (
            {
                **_base_launch_payload(),
                "stagedDagWaves": True,
                "autonomousCoordinator": False,
                "count": 2,
            },
            "STAGED_DAG_WAVES",
            None,
            None,
        ),
    }
    for case_id, (
        req_body,
        expected_style,
        expected_plan,
        expected_staffing,
    ) in forwarding_cases.items():
        state = _DagRunLaunchMockState(
            run_execution_plan=expected_plan or "GRAPH",
            run_staffing_policy=expected_staffing or "AUTO",
        )
        with _build_launch_client(state=state) as client:
            resp = client.post(_LAUNCH_ENDPOINT, json=req_body)
        assert resp.status_code == status.HTTP_201_CREATED, (case_id, resp.text)
        assert len(state.launch_bodies) == 1, case_id
        forwarded = state.launch_bodies[0]
        assert forwarded["executionStyle"] == expected_style, (case_id, forwarded)
        if expected_plan is None:
            assert "executionPlan" not in forwarded, (case_id, forwarded)
        else:
            assert forwarded["executionPlan"] == expected_plan, (case_id, forwarded)
        if expected_staffing is None:
            assert "staffingPolicy" not in forwarded, (case_id, forwarded)
        else:
            assert forwarded["staffingPolicy"] == expected_staffing, (case_id, forwarded)

    criteria: list[JsonValue] = [
        {"id": "tests-pass", "text": "All workspace tests pass"},
        {"id": "docs", "text": "README documents the new flag"},
    ]
    criteria_state = _DagRunLaunchMockState()
    with _build_launch_client(state=criteria_state) as client:
        criteria_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "acceptanceCriteria": criteria,
                "captureBaseline": True,
            },
        )
    assert criteria_resp.status_code == status.HTTP_201_CREATED, criteria_resp.text
    assert criteria_state.launch_bodies[0]["acceptanceCriteria"] == criteria
    assert criteria_state.launch_bodies[0]["captureBaseline"] is True

    # BOARD and invalid executionPlan / staffingPolicy spellings fail closed with 422 before transport.
    invalid_contract_cases: dict[str, JsonObject] = {
        "deleted_board_plan": {**_base_launch_payload(), "executionPlan": "BOARD"},
        "invalid_execution_plan": {**_base_launch_payload(), "executionPlan": "DAG"},
        "lowercase_execution_plan": {**_base_launch_payload(), "executionPlan": "graph"},
        "invalid_staffing_policy": {**_base_launch_payload(), "staffingPolicy": "HYBRID"},
        **{
            f"acceptance_{case_id}": {**_base_launch_payload(), "acceptanceCriteria": bad_criteria}
            for case_id, bad_criteria in invalid_acceptance_criteria_cases().items()
        },
    }
    for case_id, bad_body in invalid_contract_cases.items():
        bad_state = _DagRunLaunchMockState()
        with _build_launch_client(state=bad_state) as client:
            bad_resp = client.post(_LAUNCH_ENDPOINT, json=bad_body)
        assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
            case_id,
            bad_resp.text,
        )
        assert bad_state.forge_ops == [], case_id
        assert bad_state.launch_bodies == [], case_id

    for extended_state in ("REPLAN_REQUESTED", "HUMAN_REVIEW"):
        lifecycle_state = _DagRunLaunchMockState(
            run_state=extended_state,
            run_execution_plan="GRAPH",
            run_staffing_policy="AUTO",
        )
        with _build_launch_client(state=lifecycle_state) as client:
            lifecycle_resp = client.post(
                _LAUNCH_ENDPOINT,
                json={
                    **_base_launch_payload(),
                    "executionPlan": "GRAPH",
                    "staffingPolicy": "AUTO",
                    "count": 3,
                },
            )
        assert lifecycle_resp.status_code == status.HTTP_201_CREATED, (
            extended_state,
            lifecycle_resp.text,
        )
        assert lifecycle_resp.json()["run"]["state"] == extended_state

    upstream_error_cases: dict[str, tuple[int, JsonObject]] = {
        "upstream_forge_anchor_409": (
            status.HTTP_409_CONFLICT,
            {
                "code": "FORGE_ANCHOR_REQUIRED_FOR_WRITE",
                "message": "workspace write requires an existing worktree directory or Forge anchor",
                "retryable": False,
            },
        ),
        "upstream_missing_preference_409": (
            status.HTTP_409_CONFLICT,
            {
                "code": "MISSING_EXECUTION_PREFERENCE",
                "message": "member profile has no configured execution preference",
                "retryable": False,
            },
        ),
    }
    for case_id, (expected_status, expected_body) in upstream_error_cases.items():
        err_state = _DagRunLaunchMockState(launch_error=(expected_status, expected_body))
        with _build_launch_client(state=err_state) as client:
            err_resp = client.post(
                _LAUNCH_ENDPOINT,
                json={
                    **_base_launch_payload(),
                    "executionPlan": "GRAPH",
                    "staffingPolicy": "AUTO",
                    "count": 3,
                },
            )
        assert err_resp.status_code == expected_status, (case_id, err_resp.text)
        assert err_resp.json() == expected_body, (case_id, err_resp.text)


def test_console_dag_run_launch_g2_six_roles_task_lane_and_read_only_roster() -> None:
    """Verify G2 6-role roster mapping, taskLane forwarding, read-only enforcement, and 3-role compat."""
    six_role_slots: list[JsonValue] = [
        {
            "role": "COORDINATOR",
            "rosterName": "coord",
            "provider": "codex",
            "modelId": "gpt-6.2-astra",
            "effect": "high",
            "allowSubagents": True,
        },
        {
            "role": "RESEARCHER",
            "rosterName": "researcher-1",
            "provider": "agy",
            "modelId": "gemini-4-carbon",
            "effect": "high",
            "allowSubagents": True,
        },
        {
            "role": "WORKER",
            "rosterName": "worker-1",
            "provider": "codex",
            "modelId": "gpt-6-luna",
            "effect": "max",
            "writeFiles": ["app/service.py"],
        },
        {
            "role": "REVIEWER",
            "rosterName": "reviewer-1",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
            "allowSubagents": True,
        },
        {
            "role": "VERIFIER",
            "rosterName": "verifier-1",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
        },
        {
            "role": "SYNTHESIZER",
            "rosterName": "synth-1",
            "provider": "claude",
            "modelId": "claude-sonnet-5-5",
            "effect": "high",
            "allowSubagents": True,
        },
    ]
    mixed_state = _DagRunLaunchMockState()
    with _build_launch_client(state=mixed_state) as client:
        mixed_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "count": 6,
                "taskLane": "deep_architecture",
                "agentSlots": six_role_slots,
            },
        )
    assert mixed_resp.status_code == status.HTTP_201_CREATED, mixed_resp.text
    forwarded = mixed_state.launch_bodies[0]
    assert forwarded["taskLane"] == "deep_architecture"
    assert forwarded["permissions"] == {
        "allowWorkspaceWrite": True,
        "allowLocalShell": True,
        "allowNetwork": False,
    }
    forwarded_slots = forwarded["agentSlots"]
    assert isinstance(forwarded_slots, list)
    roles = [slot["role"] for slot in forwarded_slots if isinstance(slot, dict)]
    assert roles == ["COORDINATOR", "RESEARCHER", "WORKER", "REVIEWER", "VERIFIER", "SYNTHESIZER"]
    synth_slot = forwarded_slots[-1]
    assert isinstance(synth_slot, dict)
    assert synth_slot["allowSubagents"] is False

    legacy_state = _DagRunLaunchMockState()
    with _build_launch_client(state=legacy_state) as client:
        legacy_resp = client.post(_LAUNCH_ENDPOINT, json=_base_launch_payload())
    assert legacy_resp.status_code == status.HTTP_201_CREATED, legacy_resp.text
    assert "taskLane" not in legacy_state.launch_bodies[0]

    read_only_state = _DagRunLaunchMockState(live_foreign_lease=True)
    with _build_launch_client(state=read_only_state) as client:
        ro_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "count": 3,
                "taskLane": "research_synthesis",
                "agentSlots": [
                    {
                        "role": "RESEARCHER",
                        "provider": "codex",
                        "modelId": "gpt-6.2-sol",
                        "effect": "high",
                    },
                    {
                        "role": "REVIEWER",
                        "provider": "codex",
                        "modelId": "gpt-6.2-sol",
                        "effect": "xhigh",
                    },
                    {
                        "role": "SYNTHESIZER",
                        "provider": "claude",
                        "modelId": "claude-sonnet-5-5",
                        "effect": "high",
                    },
                ],
            },
        )
    assert ro_resp.status_code == status.HTTP_201_CREATED, ro_resp.text
    assert "activity.list" not in read_only_state.forge_ops
    assert read_only_state.launch_bodies[0]["approvalMode"] == "read-only"
    assert read_only_state.launch_bodies[0]["permissions"] == {
        "allowWorkspaceWrite": False,
        "allowLocalShell": False,
        "allowNetwork": False,
    }


def test_console_dag_run_launch_g2_rejects_read_only_write_escalation_and_bad_lane() -> None:
    """Fail closed before upstream calls when read-only roles declare writeFiles or taskLane is invalid."""
    write_escalation_cases: dict[str, tuple[JsonObject, int, str | None]] = {
        "researcher_write_files": (
            {
                **_base_launch_payload(),
                "agentSlots": [
                    {
                        "role": "RESEARCHER",
                        "provider": "codex",
                        "modelId": "gpt-6.2-sol",
                        "effect": "high",
                        "writeFiles": ["app/forbidden.py"],
                    }
                ],
            },
            status.HTTP_400_BAD_REQUEST,
            "READ_ONLY_ROLE_WRITE_FORBIDDEN",
        ),
        "reviewer_write_files": (
            {
                **_base_launch_payload(),
                "agentSlots": [
                    {
                        "role": "REVIEWER",
                        "provider": "codex",
                        "modelId": "gpt-6.2-sol",
                        "effect": "xhigh",
                        "writeFiles": ["app/forbidden.py"],
                    }
                ],
            },
            status.HTTP_400_BAD_REQUEST,
            "READ_ONLY_ROLE_WRITE_FORBIDDEN",
        ),
        "synthesizer_write_files": (
            {
                **_base_launch_payload(),
                "agentSlots": [
                    {
                        "role": "SYNTHESIZER",
                        "provider": "claude",
                        "modelId": "claude-sonnet-5-5",
                        "effect": "high",
                        "writeFiles": ["README.md"],
                    }
                ],
            },
            status.HTTP_400_BAD_REQUEST,
            "READ_ONLY_ROLE_WRITE_FORBIDDEN",
        ),
        "invalid_task_lane": (
            {
                **_base_launch_payload(),
                "taskLane": "nonexistent_lane",
            },
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            None,
        ),
    }
    for case_id, (payload, expected_status, expected_code) in write_escalation_cases.items():
        state = _DagRunLaunchMockState()
        with _build_launch_client(state=state) as client:
            resp = client.post(_LAUNCH_ENDPOINT, json=payload)
        assert resp.status_code == expected_status, (case_id, resp.text)
        if expected_code is not None:
            assert resp.json()["code"] == expected_code, (case_id, resp.text)
        assert state.forge_ops == [], case_id
        assert state.launch_bodies == [], case_id


def test_console_dag_run_launch_optional_turn_context_pack_is_fail_open() -> None:
    """Omitted launch flag leaves turnContextPack=None; opt-in assembles non-blocking fail-open pack."""
    legacy_state = _DagRunLaunchMockState()
    with _build_launch_client(state=legacy_state) as client:
        legacy_resp = client.post(_LAUNCH_ENDPOINT, json=_base_launch_payload())
    assert legacy_resp.status_code == status.HTTP_201_CREATED, legacy_resp.text
    assert legacy_resp.json()["turnContextPack"] is None

    opt_in_state = _DagRunLaunchMockState()
    opt_in_payload: JsonObject = {
        **_base_launch_payload(),
        "includeTurnContextPack": True,
        "turnContextPackOptions": {
            "writeFiles": ["app/console/application/dag_run/console_dag_run_launch_app.py"],
            "citedPaths": ["app/console/routers/dag_run/console_dag_run_routers.py"],
            "project": "heterarchy",
            "timeoutMs": 500,
        },
    }
    with _build_launch_client(state=opt_in_state) as client:
        opt_resp = client.post(_LAUNCH_ENDPOINT, json=opt_in_payload)
    assert opt_resp.status_code == status.HTTP_201_CREATED, opt_resp.text
    pack = opt_resp.json()["turnContextPack"]
    assert pack is not None
    assert pack["status"] in ("partial_degraded", "degraded_empty")
    assert pack["degradedReasons"]
    assert opt_in_state.launch_bodies[0]["prompt"] == _base_launch_payload()["prompt"]

    # Launch prompts > 16,000 chars still assemble a bounded non-null turnContextPack when opted in.
    long_prompt = ("Implement G3 invariants safely. " * 600).strip()
    assert len(long_prompt) > 16_000
    long_state = _DagRunLaunchMockState()
    with _build_launch_client(state=long_state) as client:
        long_resp = client.post(
            _LAUNCH_ENDPOINT,
            json={
                **_base_launch_payload(),
                "prompt": long_prompt,
                "includeTurnContextPack": True,
            },
        )
    assert long_resp.status_code == status.HTTP_201_CREATED, long_resp.text
    assert long_resp.json()["turnContextPack"] is not None


def test_console_dag_run_launch_forwards_slot_persona_skill_id_and_rejects_invalid() -> None:
    """Thread valid agentSlots[].personaSkillId upstream, omit blanks, and reject malformed IDs."""
    state = _DagRunLaunchMockState(run_staffing_policy="MANUAL")
    payload: JsonObject = {
        **_base_launch_payload(),
        "count": 3,
        "agentSlots": [
            {
                "role": "LEADER_CANDIDATE",
                "rosterName": "ceo",
                "provider": "claude",
                "modelId": "claude-fable-5-2",
                "effect": "high",
                "objective": "Coordinate run",
                "personaSkillId": "persona-quant-ceo",
            },
            {
                "role": "WORKER",
                "rosterName": "macro-1",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "objective": "Analyze macro regime",
                "personaSkillId": "persona-macro-economist",
                "writeFiles": ["app/macro.py"],
            },
            {
                "role": "VERIFIER",
                "rosterName": "verifier-1",
                "provider": "codex",
                "modelId": "gpt-6.2-sol",
                "effect": "xhigh",
                "personaSkillId": "   ",
            },
        ],
    }

    with _build_launch_client(state=state) as client:
        resp = client.post(_LAUNCH_ENDPOINT, json=payload)
    assert resp.status_code == status.HTTP_201_CREATED, resp.text
    assert len(state.launch_bodies) == 1
    assert state.launch_bodies[0]["agentSlots"] == [
        {
            "role": "COORDINATOR",
            "provider": "claude",
            "modelId": "claude-fable-5-2",
            "effect": "high",
            "allowSubagents": False,
            "objective": "Coordinate run",
            "personaSkillId": "persona-quant-ceo",
        },
        {
            "role": "WORKER",
            "provider": "agy",
            "modelId": "gemini-4-neon",
            "effect": "high",
            "allowSubagents": False,
            "objective": "Analyze macro regime",
            "personaSkillId": "persona-macro-economist",
            "writeFiles": ["app/macro.py"],
        },
        {
            "role": "VERIFIER",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
            "allowSubagents": False,
        },
    ]

    invalid_ids: dict[str, JsonValue] = {
        "uppercase": "UPPERCASE",
        "leading_dash": "-leading-dash",
        "traversal": "../etc/passwd",
        "overlong": "a" * 65,
        "non_string": 123,
    }
    for case_id, bad_id in invalid_ids.items():
        rejected_state = _DagRunLaunchMockState()
        bad_payload: JsonObject = {
            **_base_launch_payload(),
            "agentSlots": [
                {
                    "role": "WORKER",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "high",
                    "personaSkillId": bad_id,
                }
            ],
        }
        with _build_launch_client(state=rejected_state) as client:
            bad_resp = client.post(_LAUNCH_ENDPOINT, json=bad_payload)
        assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
            case_id,
            bad_resp.text,
        )
        assert rejected_state.forge_ops == [], case_id
        assert rejected_state.launch_bodies == [], case_id


def test_console_dag_run_launch_injects_scoped_r2_mcp_servers_and_supports_override(
    tmp_path: Path,
) -> None:
    local_mcp = tmp_path / "heterarchy-alexandria-mcp"
    local_mcp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    local_mcp.chmod(0o755)
    ws_dir = tmp_path / "console_ws"
    other_ws_dir = tmp_path / "foreign_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    other_ws_dir.mkdir(parents=True, exist_ok=True)

    state = _DagRunLaunchMockState()
    with _build_launch_client(state=state) as client:
        for proj_id, proj_dir in ((_WORKSPACE_ID, ws_dir), (_OTHER_WORKSPACE_ID, other_ws_dir)):
            proj_resp = client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": proj_id,
                    "display_name": proj_dir.name,
                    "host_path": str(proj_dir),
                },
            )
            assert proj_resp.status_code == status.HTTP_200_OK, proj_resp.text

        reg_global = client.put(
            "/diagnostics/console/mcp-registry/alexandria",
            json={
                "serverId": "alexandria",
                "displayName": "Alexandria Local",
                "transport": "stdio",
                "command": str(local_mcp),
                "args": ["--read-only"],
                "accessClass": "read_only",
                "scope": "global",
                "enabled": True,
            },
        )
        assert reg_global.status_code == status.HTTP_200_OK, reg_global.text

        reg_foreign = client.put(
            "/diagnostics/console/mcp-registry/foreign_only",
            json={
                "serverId": "foreign_only",
                "displayName": "Foreign Only",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:9123/mcp",
                "accessClass": "read_only",
                "scope": "workspace",
                "workspaceIds": [_OTHER_WORKSPACE_ID],
                "enabled": True,
            },
        )
        assert reg_foreign.status_code == status.HTTP_200_OK, reg_foreign.text

        auto_resp = client.post(_LAUNCH_ENDPOINT, json=_base_launch_payload())
        assert auto_resp.status_code == status.HTTP_201_CREATED, auto_resp.text
        assert len(state.launch_bodies) == 1
        assert state.launch_bodies[0].get("mcpServers") == [
            {
                "serverId": "alexandria",
                "transport": "stdio",
                "command": str(local_mcp),
                "args": ["--read-only"],
                "accessClass": "read_only",
            }
        ]

        explicit_empty_payload: JsonObject = {**_base_launch_payload(), "mcpServers": []}
        empty_resp = client.post(_LAUNCH_ENDPOINT, json=explicit_empty_payload)
        assert empty_resp.status_code == status.HTTP_201_CREATED, empty_resp.text
        assert len(state.launch_bodies) == 2
        assert "mcpServers" not in state.launch_bodies[1]

    invalid_state = _DagRunLaunchMockState()
    bad_payload: JsonObject = {
        **_base_launch_payload(),
        "mcpServers": [
            {
                "serverId": "bad-stdio",
                "transport": "stdio",
                "command": "/usr/local/bin/mcp",
                "url": "http://127.0.0.1:8080/mcp",
                "accessClass": "read_only",
            }
        ],
    }
    with _build_launch_client(state=invalid_state) as client:
        bad_resp = client.post(_LAUNCH_ENDPOINT, json=bad_payload)
    assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_resp.text
    assert invalid_state.forge_ops == []
    assert invalid_state.launch_bodies == []
