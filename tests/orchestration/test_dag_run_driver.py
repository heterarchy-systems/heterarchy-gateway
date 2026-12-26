"""Builder-based contract tests for autonomous DAG-run driver launch, pause, and resume routes."""

from pathlib import Path

import httpx
import pytest
from fastapi import status
from pydantic import JsonValue

from app.console.utils.runtime_settings_utils import sync_runtime_env_defaults
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import decode_json
from tests.orchestration.test_dag_run_routes import (
    make_client,
    member_payload,
    request_with_field,
    run_payload,
)
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_DAG_RUN_ID = "00000000-0000-0000-0000-000000000002"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_FORGE_SESSION_ID = "00000000-0000-0000-0000-000000000008"
_PARTICIPANT_ID = "00000000-0000-0000-0000-000000000006"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_WORKTREE_PATH = "/workspaces/heterarchy-worktree"
_TEAM_ID = "00000000-0000-0000-0000-000000000077"
_ORGANIZATION_ID = "00000000-0000-0000-0000-000000000078"

_GATEWAY_LAUNCH_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/launch"
_SOURCE_LAUNCH_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/launch"
_GATEWAY_LIST_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs"
_SOURCE_LIST_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs"
_GATEWAY_INSPECT_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}"
_SOURCE_INSPECT_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}"
_GATEWAY_PAUSE_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/pause"
_SOURCE_PAUSE_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/pause"
_GATEWAY_RESUME_PATH = f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/resume"
_SOURCE_RESUME_PATH = f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/resume"


def _minimal_launch_request() -> JsonValue:
    """Build a minimal valid autonomous DAG-run launch request omitting all optional fields."""
    result: JsonValue = {
        "requestId": _REQUEST_ID,
        "prompt": "Implement and verify autonomous DAG-run driver BFF pass-through",
        "count": 3,
        "coordinatorProvider": "codex",
        "coordinatorModelId": "gpt-6-astra",
        "coordinatorEffect": "high",
        "defaultWorktreePath": _WORKTREE_PATH,
    }
    return result


def invalid_acceptance_criteria_cases() -> dict[str, JsonValue]:
    """Build acceptanceCriteria values every BFF launch edge must reject before transport."""
    result: dict[str, JsonValue] = {
        "too_many": [{"id": f"c{index}", "text": "Criterion"} for index in range(13)],
        "uppercase_id": [{"id": "Tests", "text": "Criterion"}],
        "leading_hyphen_id": [{"id": "-tests", "text": "Criterion"}],
        "overlong_id": [{"id": "a" * 33, "text": "Criterion"}],
        "duplicate_id": [{"id": "dup", "text": "First"}, {"id": "dup", "text": "Second"}],
        "multi_line_text": [{"id": "tests", "text": "line one\nline two"}],
        "empty_text": [{"id": "tests", "text": ""}],
        "overlong_text": [{"id": "tests", "text": "t" * 401}],
        "unknown_item_field": [{"id": "tests", "text": "Criterion", "status": "MET"}],
    }
    return result


def _launch_response_payload(
    *, replayed: bool = False, driver_status: str = "RUNNING"
) -> JsonValue:
    """Build an Orchestration autonomous DAG-run launch response payload."""
    result: JsonValue = {
        "run": run_payload(replayed=replayed),
        "members": [member_payload(roster_name="coordinator")],
        "driverStatus": driver_status,
        "replayed": replayed,
    }
    return result


def _control_response_payload(
    *,
    run_state: str = "ACTIVE",
    driver_status: str = "PAUSED",
    terminal_disposition: JsonValue | None = None,
    include_disposition: bool = False,
    terminal_summary: JsonValue | None = None,
    include_summary: bool = False,
) -> JsonValue:
    """Build an Orchestration autonomous DAG-run pause/resume control response payload."""
    payload: dict[str, JsonValue] = {
        "run": run_payload(state=run_state),
        "members": [member_payload(roster_name="coordinator")],
        "driverStatus": driver_status,
    }
    if include_disposition or terminal_disposition is not None:
        payload["terminalDisposition"] = terminal_disposition
    if include_summary or terminal_summary is not None:
        payload["terminalSummary"] = terminal_summary
    result: JsonValue = payload
    return result


def test_launch_dag_run_forwards_omitted_and_full_payloads_and_checks_replay_status() -> None:
    for fresh_status in (201, 202):
        captured_minimal: list[httpx.Request] = []
        client_minimal = make_client(
            "POST",
            _SOURCE_LAUNCH_PATH,
            fresh_status,
            _launch_response_payload(replayed=False, driver_status="RUNNING"),
            captured_minimal,
        )
        with client_minimal:
            minimal_resp = client_minimal.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())

        assert minimal_resp.status_code == fresh_status, minimal_resp.text
        assert minimal_resp.json()["driverStatus"] == "RUNNING"
        assert minimal_resp.json()["replayed"] is False
        assert len(captured_minimal) == 1
        assert captured_minimal[0].url.path == _SOURCE_LAUNCH_PATH
        assert decode_json(captured_minimal[0].content) == {
            "requestId": _REQUEST_ID,
            "prompt": "Implement and verify autonomous DAG-run driver BFF pass-through",
            "count": 3,
            "coordinatorProvider": "codex",
            "coordinatorModelId": "gpt-6-astra",
            "coordinatorEffect": "high",
            "defaultWorktreePath": _WORKTREE_PATH,
        }

    full_request: JsonValue = {
        "requestId": _REQUEST_ID,
        "title": "Autonomous DAG-Run Full Launch",
        "prompt": "Execute staged DAG waves",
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
                "personaSkillId": "persona-macro-economist",
                "writeFiles": ["app/foo.py"],
            },
            {
                "role": "VERIFIER",
                "provider": "codex",
                "modelId": "gpt-6.2-sol",
                "effect": "xhigh",
                "personaSkillId": "   ",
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
        "teamId": _TEAM_ID,
        "organizationId": _ORGANIZATION_ID,
        "acceptanceCriteria": [
            {"id": "tests-pass", "text": "All workspace tests pass"},
            {"id": "0-docs", "text": "README documents the new flag"},
        ],
        "captureBaseline": False,
        "scopedSource": {
            "repositories": [
                {
                    "root": "repo-a",
                    "expectedHeadCommitOid": "1" * 40,
                    "untrackedPaths": ["repo-a/new.rs"],
                },
                {
                    "root": "repo-b",
                    "expectedHeadCommitOid": "2" * 40,
                },
            ],
        },
    }
    full_reply = _launch_response_payload(replayed=True, driver_status="RUNNING")
    assert isinstance(full_reply, dict) and isinstance(full_reply["run"], dict)
    full_reply["run"] = {
        **full_reply["run"],
        "teamId": _TEAM_ID,
        "organizationId": _ORGANIZATION_ID,
    }
    captured_full: list[httpx.Request] = []
    client_full = make_client("POST", _SOURCE_LAUNCH_PATH, 200, full_reply, captured_full)
    with client_full:
        full_resp = client_full.post(_GATEWAY_LAUNCH_PATH, json=full_request)

    assert full_resp.status_code == 200, full_resp.text
    assert full_resp.json()["replayed"] is True
    assert full_resp.json()["run"]["teamId"] == _TEAM_ID
    assert full_resp.json()["run"]["organizationId"] == _ORGANIZATION_ID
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
            "personaSkillId": "persona-macro-economist",
            "writeFiles": ["app/foo.py"],
        },
        {
            "role": "VERIFIER",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
            "allowSubagents": False,
        },
    ]
    assert forwarded_full["acceptanceCriteria"] == [
        {"id": "tests-pass", "text": "All workspace tests pass"},
        {"id": "0-docs", "text": "README documents the new flag"},
    ]
    assert forwarded_full["captureBaseline"] is False
    assert forwarded_full["scopedSource"] == full_request["scopedSource"]
    assert forwarded_full["teamId"] == _TEAM_ID
    assert forwarded_full["organizationId"] == _ORGANIZATION_ID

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


def test_launch_dag_run_rejects_invalid_inputs_and_foreign_scope_before_transport() -> None:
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
        "board_execution_plan_deleted": request_with_field(base, "executionPlan", "BOARD"),
        "invalid_slot_role": request_with_field(
            base,
            "agentSlots",
            [{"role": "MONITOR", "provider": "codex", "modelId": "m", "effect": "high"}],
        ),
        "invalid_slot_persona_uppercase": request_with_field(
            base,
            "agentSlots",
            [
                {
                    "role": "WORKER",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "high",
                    "personaSkillId": "INVALID_SLUG",
                }
            ],
        ),
        "invalid_slot_persona_traversal": request_with_field(
            base,
            "agentSlots",
            [
                {
                    "role": "WORKER",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "high",
                    "personaSkillId": "../etc/passwd",
                }
            ],
        ),
        "invalid_scoped_source_head": request_with_field(
            base,
            "scopedSource",
            {
                "repositories": [
                    {
                        "root": "repo-a",
                        "expectedHeadCommitOid": "A" * 40,
                    }
                ]
            },
        ),
        "unknown_scoped_source_field": request_with_field(
            base,
            "scopedSource",
            {
                "repositories": [
                    {
                        "root": "repo-a",
                        "expectedHeadCommitOid": "1" * 40,
                        "unexpected": True,
                    }
                ]
            },
        ),
        "invalid_slot_persona_overlong": request_with_field(
            base,
            "agentSlots",
            [
                {
                    "role": "WORKER",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "high",
                    "personaSkillId": "a" * 65,
                }
            ],
        ),
        "blank_worktree_path": request_with_field(base, "defaultWorktreePath", " \t "),
        "blank_excluded_model": request_with_field(base, "excludedModels", [""]),
        "blank_reused_roster": request_with_field(base, "reusedRosterNames", ["  "]),
        "unknown_extra_field": request_with_field(base, "unexpectedField", True),
        "organization_without_team": request_with_field(base, "organizationId", _ORGANIZATION_ID),
        "nil_organization": request_with_field(
            request_with_field(base, "teamId", _TEAM_ID),
            "organizationId",
            "00000000-0000-0000-0000-000000000000",
        ),
        **{
            f"acceptance_{case_id}": request_with_field(base, "acceptanceCriteria", criteria)
            for case_id, criteria in invalid_acceptance_criteria_cases().items()
        },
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


def test_launch_dag_run_fails_closed_on_foreign_entities_and_bad_driver_status() -> None:
    cases: dict[str, JsonValue] = {
        "foreign_run": {
            "run": run_payload(workspace_id="00000000-0000-0000-0000-000000000099"),
            "members": [],
            "driverStatus": "RUNNING",
            "replayed": False,
        },
        "foreign_member": {
            "run": run_payload(),
            "members": [member_payload(dag_run_id="00000000-0000-0000-0000-000000000099")],
            "driverStatus": "RUNNING",
            "replayed": False,
        },
        "invalid_driver_status": {
            "run": run_payload(),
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


def test_pause_and_resume_dag_run_forward_strict_contracts_and_reject_mismatches() -> None:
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

    resume_payload: JsonValue = {
        "requestId": _REQUEST_ID,
        "defaultWorktreePath": _WORKTREE_PATH,
        "approvalMode": "full-access",
        "excludedModels": ["retired-b"],
        "forgeSessionId": _FORGE_SESSION_ID,
    }
    for resume_status in (200, 202):
        captured_resume: list[httpx.Request] = []
        client_resume = make_client(
            "POST",
            _SOURCE_RESUME_PATH,
            resume_status,
            _control_response_payload(
                driver_status="RUNNING",
                terminal_disposition="DELIVERED",
                include_disposition=True,
                terminal_summary="Coordinator synthesis summary",
                include_summary=True,
            ),
            captured_resume,
        )
        with client_resume:
            resume_resp = client_resume.post(_GATEWAY_RESUME_PATH, json=resume_payload)
        assert resume_resp.status_code == resume_status, resume_resp.text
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
        "code": "dag_run_not_active",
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


def test_launch_dag_run_accepts_graph_execution_plan_and_rejects_invalid() -> None:
    valid_run = request_with_field(
        request_with_field(run_payload(), "executionPlan", "GRAPH"),
        "staffingPolicy",
        "AUTO",
    )
    valid_payload: JsonValue = {
        "run": valid_run,
        "members": [member_payload(roster_name="coordinator")],
        "driverStatus": "RUNNING",
        "replayed": False,
    }
    captured_valid: list[httpx.Request] = []
    with make_client("POST", _SOURCE_LAUNCH_PATH, 201, valid_payload, captured_valid) as client:
        ok_resp = client.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
    assert ok_resp.status_code == 201, ok_resp.text
    assert ok_resp.json()["run"]["executionPlan"] == "GRAPH"
    assert ok_resp.json()["run"]["staffingPolicy"] == "AUTO"

    for bad_plan in ("BOARD", "INVALID_PLAN"):
        invalid_run = request_with_field(run_payload(), "executionPlan", bad_plan)
        invalid_payload: JsonValue = {
            "run": invalid_run,
            "members": [member_payload(roster_name="coordinator")],
            "driverStatus": "RUNNING",
            "replayed": False,
        }
        captured_invalid: list[httpx.Request] = []
        with make_client(
            "POST", _SOURCE_LAUNCH_PATH, 201, invalid_payload, captured_invalid
        ) as client:
            bad_resp = client.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
        assert bad_resp.status_code == 502
        assert bad_resp.json()["code"] == "orchestration_invalid_payload"


def test_launch_request_forwards_optional_execution_contract_and_rejects_invalid_values() -> None:
    req_with_contract = request_with_field(
        request_with_field(_minimal_launch_request(), "executionPlan", "GRAPH"),
        "staffingPolicy",
        "MANUAL",
    )
    captured: list[httpx.Request] = []
    with make_client("POST", _SOURCE_LAUNCH_PATH, 201, _launch_response_payload(), captured) as (
        client
    ):
        resp = client.post(_GATEWAY_LAUNCH_PATH, json=req_with_contract)
    assert resp.status_code == 201, resp.text
    forwarded = decode_json(captured[0].content)
    assert isinstance(forwarded, dict)
    assert forwarded["executionPlan"] == "GRAPH"
    assert forwarded["staffingPolicy"] == "MANUAL"

    invalid_cases: dict[str, JsonValue] = {
        "invalid_execution_plan": request_with_field(
            _minimal_launch_request(), "executionPlan", "UNKNOWN"
        ),
        "invalid_staffing_policy": request_with_field(
            _minimal_launch_request(), "staffingPolicy", "manual"
        ),
    }
    for case_id, bad_req in invalid_cases.items():
        bad_captured: list[httpx.Request] = []
        with make_client(
            "POST", _SOURCE_LAUNCH_PATH, 201, _launch_response_payload(), bad_captured
        ) as client:
            bad_resp = client.post(_GATEWAY_LAUNCH_PATH, json=bad_req)
        assert bad_resp.status_code == 422, (case_id, bad_resp.text)
        assert bad_captured == [], case_id


def test_lifecycle_states_decode_across_status_list_and_resume_and_reject_unknown() -> None:
    extended_states: tuple[str, ...] = ("REPLAN_REQUESTED", "HUMAN_REVIEW")
    for run_state in extended_states:
        inspect_payload: JsonValue = {
            "run": run_payload(state=run_state),
            "members": [member_payload(roster_name="coordinator")],
            "verdicts": [],
            "acceptanceCriteria": [],
            "driverStatus": "PAUSED" if run_state == "HUMAN_REVIEW" else "RUNNING",
        }
        captured_inspect: list[httpx.Request] = []
        with make_client("GET", _SOURCE_INSPECT_PATH, 200, inspect_payload, captured_inspect) as (
            client
        ):
            inspect_resp = client.get(_GATEWAY_INSPECT_PATH)
        assert inspect_resp.status_code == 200, (run_state, inspect_resp.text)
        assert inspect_resp.json()["run"]["state"] == run_state

        list_payload: JsonValue = {"runs": [run_payload(state=run_state)]}
        captured_list: list[httpx.Request] = []
        with make_client("GET", _SOURCE_LIST_PATH, 200, list_payload, captured_list) as client:
            list_resp = client.get(_GATEWAY_LIST_PATH)
        assert list_resp.status_code == 200, (run_state, list_resp.text)
        assert list_resp.json()["runs"][0]["state"] == run_state

        captured_resume: list[httpx.Request] = []
        with make_client(
            "POST",
            _SOURCE_RESUME_PATH,
            200,
            _control_response_payload(run_state=run_state, driver_status="RUNNING"),
            captured_resume,
        ) as client:
            resume_resp = client.post(
                _GATEWAY_RESUME_PATH,
                json={"requestId": _REQUEST_ID, "defaultWorktreePath": _WORKTREE_PATH},
            )
        assert resume_resp.status_code == 200, (run_state, resume_resp.text)
        assert resume_resp.json()["run"]["state"] == run_state

    captured_unknown: list[httpx.Request] = []
    with make_client(
        "GET",
        _SOURCE_LIST_PATH,
        200,
        {"runs": [run_payload(state="UNRECOGNIZED_PHASE")]},
        captured_unknown,
    ) as client:
        unknown_resp = client.get(_GATEWAY_LIST_PATH)
    assert unknown_resp.status_code == 502
    assert unknown_resp.json()["code"] == "orchestration_invalid_payload"


def test_launch_and_resume_preserve_deterministic_422_and_409_error_codes_and_fail_closed() -> None:
    launch_errors: dict[str, tuple[int, JsonValue]] = {
        "roster_422": (
            422,
            {
                "code": "INVALID_ROSTER_POLICY",
                "message": "manual staffing policy requires explicit agentSlots",
                "retryable": False,
            },
        ),
        "forge_anchor_409": (
            409,
            {
                "code": "FORGE_ANCHOR_REQUIRED_FOR_WRITE",
                "message": "workspace write requires an existing worktree directory or Forge anchor",
                "retryable": False,
            },
        ),
    }
    for case_id, (expected_status, error_body) in launch_errors.items():
        captured: list[httpx.Request] = []
        with make_client("POST", _SOURCE_LAUNCH_PATH, expected_status, error_body, captured) as (
            client
        ):
            resp = client.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
        assert resp.status_code == expected_status, (case_id, resp.text)
        assert resp.json() == error_body, (case_id, resp.text)

    resume_errors: dict[str, tuple[int, JsonValue]] = {
        "missing_preference_409": (
            409,
            {
                "code": "MISSING_EXECUTION_PREFERENCE",
                "message": "cannot resume DAG run: member has no execution preference",
                "retryable": False,
            },
        ),
        "forge_anchor_409": (
            409,
            {
                "code": "FORGE_ANCHOR_REQUIRED_FOR_WRITE",
                "message": "workspace write requires an existing worktree directory or Forge anchor",
                "retryable": False,
            },
        ),
    }
    resume_body: JsonValue = {
        "requestId": _REQUEST_ID,
        "defaultWorktreePath": _WORKTREE_PATH,
    }
    for case_id, (expected_status, error_body) in resume_errors.items():
        captured_resume: list[httpx.Request] = []
        with make_client(
            "POST", _SOURCE_RESUME_PATH, expected_status, error_body, captured_resume
        ) as client:
            resp = client.post(_GATEWAY_RESUME_PATH, json=resume_body)
        assert resp.status_code == expected_status, (case_id, resp.text)
        assert resp.json() == error_body, (case_id, resp.text)

    captured_malformed: list[httpx.Request] = []
    with make_client(
        "POST",
        _SOURCE_RESUME_PATH,
        409,
        {"detail": "non-contract error"},
        captured_malformed,
    ) as client:
        malformed_resp = client.post(_GATEWAY_RESUME_PATH, json=resume_body)
    assert malformed_resp.status_code == 502
    assert malformed_resp.json()["code"] == "orchestration_invalid_payload"


def test_launch_dag_run_injects_scoped_r2_mcp_servers_syncs_runner_and_validates_wire(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local_mcp = tmp_path / "heterarchy-alexandria-mcp"
    local_mcp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    local_mcp.chmod(0o755)
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    other_ws_id = "99999999-9999-4999-8999-999999999999"
    other_ws_dir = tmp_path / "other_ws"
    other_ws_dir.mkdir(parents=True, exist_ok=True)

    runner_sync_bodies: list[JsonObject] = []
    launch_bodies: list[JsonObject] = []
    runner_should_fail = False

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/cli/config":
            decoded = decode_json(request.content)
            assert isinstance(decoded, dict)
            runner_sync_bodies.append(decoded)
            if runner_should_fail:
                return httpx.Response(
                    503,
                    json={"detail": "runner unavailable"},
                    request=request,
                )
            return httpx.Response(200, json=decoded, request=request)
        if request.method == "POST" and request.url.path == _SOURCE_LAUNCH_PATH:
            decoded = decode_json(request.content)
            assert isinstance(decoded, dict)
            launch_bodies.append(decoded)
            return httpx.Response(
                201,
                json=_launch_response_payload(driver_status="RUNNING"),
                request=request,
            )
        return httpx.Response(
            404,
            json={"detail": f"unexpected {request.method} {request.url.path}"},
            request=request,
        )

    with (
        GatewayTestClientBuilder()
        .with_handler(handler)
        .with_runner_config_handler(handler)
        .build_client() as client
    ):
        for proj_id, proj_dir in ((_WORKSPACE_ID, ws_dir), (other_ws_id, other_ws_dir)):
            reg_ws = client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": proj_id,
                    "display_name": proj_dir.name,
                    "host_path": str(proj_dir),
                },
            )
            assert reg_ws.status_code == status.HTTP_200_OK, reg_ws.text

        registrations: list[tuple[str, JsonObject]] = [
            (
                "alexandria",
                {
                    "displayName": "Alexandria Local",
                    "transport": "stdio",
                    "command": str(local_mcp),
                    "args": [],
                    "accessClass": "read_only",
                    "scope": "global",
                    "enabled": True,
                },
            ),
            (
                "ws_http",
                {
                    "displayName": "Workspace HTTP",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8787/mcp",
                    "accessClass": "write_capable",
                    "scope": "workspace",
                    "workspaceIds": [_WORKSPACE_ID],
                    "enabled": True,
                },
            ),
            (
                "disabled_ws",
                {
                    "displayName": "Disabled WS",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8788/mcp",
                    "accessClass": "read_only",
                    "scope": "workspace",
                    "workspaceIds": [_WORKSPACE_ID],
                    "enabled": False,
                },
            ),
            (
                "foreign_ws",
                {
                    "displayName": "Foreign WS",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8789/mcp",
                    "accessClass": "read_only",
                    "scope": "workspace",
                    "workspaceIds": [other_ws_id],
                    "enabled": True,
                },
            ),
        ]
        for server_id, reg_body in registrations:
            put_resp = client.put(
                f"/diagnostics/console/mcp-registry/{server_id}",
                json={"serverId": server_id, **reg_body},
            )
            assert put_resp.status_code == status.HTTP_200_OK, (server_id, put_resp.text)

        runner_sync_bodies.clear()
        launch_resp = client.post(_GATEWAY_LAUNCH_PATH, json=_minimal_launch_request())
        assert launch_resp.status_code == status.HTTP_201_CREATED, launch_resp.text
        assert len(runner_sync_bodies) == 1
        assert len(launch_bodies) == 1
        forwarded_mcp = launch_bodies[0].get("mcpServers")
        assert isinstance(forwarded_mcp, list)
        by_id: dict[str, JsonObject] = {}
        for entry in forwarded_mcp:
            assert isinstance(entry, dict)
            entry_id = entry.get("serverId")
            assert isinstance(entry_id, str)
            by_id[entry_id] = entry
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
        override_empty = request_with_field(_minimal_launch_request(), "mcpServers", [])
        empty_resp = client.post(_GATEWAY_LAUNCH_PATH, json=override_empty)
        assert empty_resp.status_code == status.HTTP_201_CREATED, empty_resp.text
        assert len(launch_bodies) == 2
        assert "mcpServers" not in launch_bodies[1]

    too_many: list[JsonValue] = [
        {
            "serverId": f"srv-{index}",
            "transport": "streamable_http",
            "url": f"http://127.0.0.1:{9000 + index}/mcp",
            "accessClass": "read_only",
        }
        for index in range(17)
    ]
    invalid_mcp_cases: list[tuple[str, list[JsonValue]]] = [
        (
            "stdio_with_url",
            [
                {
                    "serverId": "bad-stdio",
                    "transport": "stdio",
                    "command": "/usr/local/bin/mcp",
                    "url": "http://127.0.0.1:8080/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "stdio_relative_cmd",
            [
                {
                    "serverId": "bad-rel",
                    "transport": "stdio",
                    "command": "bin/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "stdio_dot_dot",
            [
                {
                    "serverId": "bad-dotdot",
                    "transport": "stdio",
                    "command": "/usr/local/../bin/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "stdio_forbidden_build_root",
            [
                {
                    "serverId": "bad-ssd",
                    "transport": "stdio",
                    "command": "/Volumes/256.SSD/RustBuild/bin/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "http_with_command",
            [
                {
                    "serverId": "bad-http-cmd",
                    "transport": "streamable_http",
                    "command": "/usr/local/bin/mcp",
                    "url": "http://127.0.0.1:8080/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "http_with_creds",
            [
                {
                    "serverId": "bad-creds",
                    "transport": "streamable_http",
                    "url": "https://user:secret@127.0.0.1:8080/mcp",
                    "accessClass": "read_only",
                }
            ],
        ),
        (
            "duplicate_ids",
            [
                {
                    "serverId": "dup-id",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8081/mcp",
                    "accessClass": "read_only",
                },
                {
                    "serverId": "dup-id",
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8082/mcp",
                    "accessClass": "read_only",
                },
            ],
        ),
        ("exceeds_max_16", too_many),
    ]
    for case_id, bad_servers in invalid_mcp_cases:
        captured_bad: list[httpx.Request] = []
        with make_client(
            "POST",
            _SOURCE_LAUNCH_PATH,
            201,
            _launch_response_payload(driver_status="RUNNING"),
            captured_bad,
        ) as client:
            sync_runtime_env_defaults(
                public_origin=None,
                excluded_build_root="/Volumes/256.SSD/RustBuild",
                rust_build_root=None,
                console_media_dir=None,
            )
            bad_resp = client.post(
                _GATEWAY_LAUNCH_PATH,
                json=request_with_field(_minimal_launch_request(), "mcpServers", bad_servers),
            )
        assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
            case_id,
            bad_resp.text,
        )
        assert captured_bad == [], case_id
