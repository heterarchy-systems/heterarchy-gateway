"""Builder-based contract tests for autonomous Swarm driver launch, pause, and resume routes."""

import httpx
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.orchestration.test_swarm_runs import (
    channel_payload,
    make_client,
    member_payload,
    request_with_field,
    run_payload,
)

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_SWARM_RUN_ID = "00000000-0000-0000-0000-000000000002"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_FORGE_SESSION_ID = "00000000-0000-0000-0000-000000000008"
_PARTICIPANT_ID = "00000000-0000-0000-0000-000000000006"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_WORKTREE_PATH = "/workspaces/heterarchy-worktree"

_GATEWAY_LAUNCH_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/swarms/launch"
_SOURCE_LAUNCH_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/swarms/launch"
_GATEWAY_PAUSE_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/swarms/{_SWARM_RUN_ID}/pause"
_SOURCE_PAUSE_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/swarms/{_SWARM_RUN_ID}/pause"
_GATEWAY_RESUME_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/swarms/{_SWARM_RUN_ID}/resume"
_SOURCE_RESUME_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/swarms/{_SWARM_RUN_ID}/resume"


def _minimal_launch_request() -> JsonValue:
    """Build a minimal valid autonomous Swarm launch request omitting all optional fields."""
    result: JsonValue = {
        "requestId": _REQUEST_ID,
        "prompt": "Implement and verify autonomous Swarm driver BFF pass-through",
        "mode": {"kind": "STANDALONE", "hybridTarget": None},
        "count": 3,
        "coordinatorProvider": "codex",
        "coordinatorModelId": "gpt-6-astra",
        "coordinatorEffect": "high",
        "defaultWorktreePath": _WORKTREE_PATH,
    }
    return result


def _launch_response_payload(
    *, replayed: bool = False, driver_status: str = "RUNNING"
) -> JsonValue:
    """Build an Orchestration autonomous Swarm launch response payload."""
    result: JsonValue = {
        "run": run_payload(replayed=replayed),
        "mainChannel": channel_payload(name="main"),
        "members": [member_payload(roster_name="coordinator")],
        "driverStatus": driver_status,
        "replayed": replayed,
    }
    return result


def _control_response_payload(
    *,
    driver_status: str = "PAUSED",
    terminal_disposition: JsonValue | None = None,
    include_disposition: bool = False,
    terminal_summary: JsonValue | None = None,
    include_summary: bool = False,
) -> JsonValue:
    """Build an Orchestration autonomous Swarm pause/resume control response payload."""
    payload: dict[str, JsonValue] = {
        "run": run_payload(),
        "members": [member_payload(roster_name="coordinator")],
        "driverStatus": driver_status,
    }
    if include_disposition or terminal_disposition is not None:
        payload["terminalDisposition"] = terminal_disposition
    if include_summary or terminal_summary is not None:
        payload["terminalSummary"] = terminal_summary
    result: JsonValue = payload
    return result


def test_launch_swarm_forwards_omitted_and_full_payloads_and_checks_replay_status() -> None:
    captured_minimal: list[httpx.Request] = []
    client_minimal = make_client(
        "POST",
        _SOURCE_LAUNCH_PATH,
        201,
        _launch_response_payload(replayed=False, driver_status="RUNNING"),
        captured_minimal,
    )
    with client_minimal:
        minimal_resp = client_minimal.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())

    assert minimal_resp.status_code == 201, minimal_resp.text
    assert minimal_resp.json()["driverStatus"] == "RUNNING"
    assert minimal_resp.json()["replayed"] is False
    assert len(captured_minimal) == 1
    assert captured_minimal[0].url.path == _SOURCE_LAUNCH_PATH
    assert decode_json(captured_minimal[0].content) == {
        "requestId": _REQUEST_ID,
        "prompt": "Implement and verify autonomous Swarm driver BFF pass-through",
        "mode": {"kind": "STANDALONE"},
        "count": 3,
        "coordinatorProvider": "codex",
        "coordinatorModelId": "gpt-6-astra",
        "coordinatorEffect": "high",
        "defaultWorktreePath": _WORKTREE_PATH,
    }

    full_request: JsonValue = {
        "requestId": _REQUEST_ID,
        "title": "Autonomous Swarm Full Launch",
        "prompt": "Execute staged DAG waves",
        "mode": {"kind": "STANDALONE", "hybridTarget": None},
        "executionStyle": "STAGED_DAG_WAVES",
        "count": 4,
        "coordinatorProvider": "claude",
        "coordinatorModelId": "claude-sonnet-5-5",
        "coordinatorEffect": "high",
        "agentSlots": [
            {
                "role": "WORKER",
                "provider": "auto",
                "modelId": "gpt-6-luna",
                "effect": "medium",
                "objective": "Implement worker slice",
                "writeFiles": ["app/foo.py"],
            },
        ],
        "excludedModels": ["retired-a", "retired-a"],
        "approvalMode": "approve_for_me",
        "permissions": {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": False,
        },
        "defaultWorktreePath": _WORKTREE_PATH,
        "scope": {
            "workspaceId": _WORKSPACE_ID,
            "locationId": _LOCATION_ID,
            "locationRevision": 1,
            "workspaceRevision": 2,
            "locator": "hf1:loc:1:root",
        },
        "forgeSessionId": _FORGE_SESSION_ID,
        "participantId": _PARTICIPANT_ID,
        "startFromWaveIndex": 1,
        "priorWaveContext": "Wave 0 summary",
        "reusedRosterNames": ["coordinator"],
    }
    captured_full: list[httpx.Request] = []
    client_full = make_client(
        "POST",
        _SOURCE_LAUNCH_PATH,
        200,
        _launch_response_payload(replayed=True, driver_status="RUNNING"),
        captured_full,
    )
    with client_full:
        full_resp = client_full.post(_GATEWAY_LAUNCH_PATH, json=full_request)

    assert full_resp.status_code == 200, full_resp.text
    assert full_resp.json()["replayed"] is True
    forwarded_full = decode_json(captured_full[0].content)
    assert isinstance(forwarded_full, dict)
    assert forwarded_full["approvalMode"] == "workspace-write"
    assert forwarded_full["excludedModels"] == ["retired-a"]
    assert forwarded_full["executionStyle"] == "STAGED_DAG_WAVES"
    assert forwarded_full["agentSlots"] == [
        {
            "role": "WORKER",
            "provider": "auto",
            "modelId": "gpt-6-luna",
            "effect": "medium",
            "allowSubagents": False,
            "objective": "Implement worker slice",
            "writeFiles": ["app/foo.py"],
        }
    ]

    captured_mismatch: list[httpx.Request] = []
    client_mismatch = make_client(
        "POST",
        _SOURCE_LAUNCH_PATH,
        201,
        _launch_response_payload(replayed=True),
        captured_mismatch,
    )
    with client_mismatch:
        mismatch_resp = client_mismatch.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
    assert mismatch_resp.status_code == 502
    assert mismatch_resp.json()["code"] == "orchestration_invalid_payload"


def test_launch_swarm_rejects_invalid_inputs_and_foreign_scope_before_transport() -> None:
    base = _minimal_launch_request()
    invalid_cases: dict[str, JsonValue] = {
        "nil_request_id": request_with_field(
            base, "requestId", "00000000-0000-0000-0000-000000000000"
        ),
        "blank_prompt": request_with_field(base, "prompt", "   "),
        "zero_count": request_with_field(base, "count", 0),
        "exceeds_count": request_with_field(base, "count", 13),
        "auto_coordinator_provider": request_with_field(base, "coordinatorProvider", "auto"),
        "invalid_execution_style": request_with_field(base, "executionStyle", "LEGACY"),
        "invalid_slot_role": request_with_field(
            base,
            "agentSlots",
            [{"role": "MONITOR", "provider": "codex", "modelId": "m", "effect": "high"}],
        ),
        "blank_worktree_path": request_with_field(base, "defaultWorktreePath", " \t "),
        "blank_excluded_model": request_with_field(base, "excludedModels", [""]),
        "blank_reused_roster": request_with_field(base, "reusedRosterNames", ["  "]),
        "unknown_extra_field": request_with_field(base, "unexpectedField", True),
    }
    for case_id, payload in invalid_cases.items():
        captured: list[httpx.Request] = []
        client = make_client("POST", _SOURCE_LAUNCH_PATH, 201, _launch_response_payload(), captured)
        with client:
            response = client.post(_GATEWAY_LAUNCH_PATH, json=payload)
        assert response.status_code == 422, (case_id, response.text)
        assert captured == [], case_id

    foreign_scope = request_with_field(
        base,
        "scope",
        {
            "workspaceId": "00000000-0000-0000-0000-000000000099",
            "locationId": _LOCATION_ID,
            "locationRevision": 1,
            "workspaceRevision": 1,
            "locator": "hf1:loc:1:root",
        },
    )
    captured_scope: list[httpx.Request] = []
    client_scope = make_client(
        "POST", _SOURCE_LAUNCH_PATH, 201, _launch_response_payload(), captured_scope
    )
    with client_scope:
        scope_resp = client_scope.post(_GATEWAY_LAUNCH_PATH, json=foreign_scope)
    assert scope_resp.status_code == 400
    assert captured_scope == []


def test_launch_swarm_fails_closed_on_foreign_entities_and_bad_driver_status() -> None:
    cases: dict[str, JsonValue] = {
        "foreign_run": {
            "run": run_payload(workspace_id="00000000-0000-0000-0000-000000000099"),
            "mainChannel": channel_payload(name="main"),
            "members": [],
            "driverStatus": "RUNNING",
            "replayed": False,
        },
        "foreign_member": {
            "run": run_payload(),
            "mainChannel": channel_payload(name="main"),
            "members": [member_payload(swarm_run_id="00000000-0000-0000-0000-000000000099")],
            "driverStatus": "RUNNING",
            "replayed": False,
        },
        "invalid_driver_status": {
            "run": run_payload(),
            "mainChannel": channel_payload(name="main"),
            "members": [],
            "driverStatus": "STOPPED",
            "replayed": False,
        },
    }
    for case_id, source_body in cases.items():
        captured: list[httpx.Request] = []
        client = make_client("POST", _SOURCE_LAUNCH_PATH, 201, source_body, captured)
        with client:
            response = client.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
        assert response.status_code == 502, (case_id, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", case_id


def test_pause_and_resume_swarm_forward_strict_contracts_and_reject_mismatches() -> None:
    captured_pause: list[httpx.Request] = []
    client_pause = make_client(
        "POST",
        _SOURCE_PAUSE_PATH,
        200,
        _control_response_payload(driver_status="PAUSED"),
        captured_pause,
    )
    with client_pause:
        pause_resp = client_pause.post(_GATEWAY_PAUSE_PATH, json={})
    assert pause_resp.status_code == 200, pause_resp.text
    assert pause_resp.json()["driverStatus"] == "PAUSED"
    assert pause_resp.json()["terminalDisposition"] is None
    assert pause_resp.json()["terminalSummary"] is None
    assert decode_json(captured_pause[0].content) == {}

    captured_resume: list[httpx.Request] = []
    client_resume = make_client(
        "POST",
        _SOURCE_RESUME_PATH,
        200,
        _control_response_payload(
            driver_status="RUNNING",
            terminal_disposition="DELIVERED",
            include_disposition=True,
            terminal_summary="Coordinator synthesis summary",
            include_summary=True,
        ),
        captured_resume,
    )
    resume_payload: JsonValue = {
        "requestId": _REQUEST_ID,
        "defaultWorktreePath": _WORKTREE_PATH,
        "approvalMode": "full-access",
        "excludedModels": ["retired-b"],
        "forgeSessionId": _FORGE_SESSION_ID,
    }
    with client_resume:
        resume_resp = client_resume.post(_GATEWAY_RESUME_PATH, json=resume_payload)
    assert resume_resp.status_code == 200, resume_resp.text
    assert resume_resp.json()["driverStatus"] == "RUNNING"
    assert resume_resp.json()["terminalDisposition"] == "DELIVERED"
    assert resume_resp.json()["terminalSummary"] == "Coordinator synthesis summary"
    assert decode_json(captured_resume[0].content) == {
        "requestId": _REQUEST_ID,
        "defaultWorktreePath": _WORKTREE_PATH,
        "approvalMode": "full-access",
        "excludedModels": ["retired-b"],
        "forgeSessionId": _FORGE_SESSION_ID,
    }

    captured_conflict: list[httpx.Request] = []
    conflict_body: JsonValue = {
        "code": "swarm_not_active",
        "message": "Run is already settled",
        "retryable": False,
    }
    client_conflict = make_client(
        "POST", _SOURCE_RESUME_PATH, 409, conflict_body, captured_conflict
    )
    with client_conflict:
        conflict_resp = client_conflict.post(
            _GATEWAY_RESUME_PATH,
            json={"requestId": _REQUEST_ID, "defaultWorktreePath": _WORKTREE_PATH},
        )
    assert conflict_resp.status_code == 409
    assert conflict_resp.json() == conflict_body

    captured_bad_disp: list[httpx.Request] = []
    client_bad_disp = make_client(
        "POST",
        _SOURCE_PAUSE_PATH,
        200,
        _control_response_payload(
            driver_status="IDLE",
            terminal_disposition="UNKNOWN_DISPOSITION",
            include_disposition=True,
        ),
        captured_bad_disp,
    )
    with client_bad_disp:
        bad_disp_resp = client_bad_disp.post(_GATEWAY_PAUSE_PATH, json={"requestId": _REQUEST_ID})
    assert bad_disp_resp.status_code == 502
    assert bad_disp_resp.json()["code"] == "orchestration_invalid_payload"

    captured_overlong: list[httpx.Request] = []
    client_overlong = make_client(
        "POST",
        _SOURCE_PAUSE_PATH,
        200,
        _control_response_payload(
            driver_status="IDLE",
            terminal_disposition="HOLD_UNRESOLVED",
            include_disposition=True,
            terminal_summary="x" * 32_769,
            include_summary=True,
        ),
        captured_overlong,
    )
    with client_overlong:
        overlong_resp = client_overlong.post(_GATEWAY_PAUSE_PATH, json={"requestId": _REQUEST_ID})
    assert overlong_resp.status_code == 502
    assert overlong_resp.json()["code"] == "orchestration_invalid_payload"
