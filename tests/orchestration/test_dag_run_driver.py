"""Contract tests for the autonomous DAG-run driver: launch submission, pause, and resume."""

import asyncio
from uuid import UUID

import httpx
import pytest
from pydantic import JsonValue, ValidationError

from app.console.utils.runtime_settings_utils import sync_runtime_env_defaults
from app.orchestration.application.dag_run.dag_run_driver_app import DagRunDriverApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_driver_types import (
    LaunchAutonomousDagRunResponseDict,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.types.json_contract import decode_json
from tests.orchestration.test_dag_run_routes import (
    make_client,
    member_payload,
    request_with_field,
    run_payload,
)

_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_DAG_RUN_ID = "00000000-0000-0000-0000-000000000002"
_REQUEST_ID = "00000000-0000-0000-0000-000000000007"
_PARTICIPANT_ID = "00000000-0000-0000-0000-000000000006"
_LOCATION_ID = "00000000-0000-0000-0000-000000000010"
_WORKTREE_PATH = "/workspaces/heterarchy-worktree"
_TEAM_ID = "00000000-0000-0000-0000-000000000077"
_ORGANIZATION_ID = "00000000-0000-0000-0000-000000000078"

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


def _submit_launch(
    *,
    request: JsonValue,
    source_status: int,
    source_body: JsonValue,
    captured: list[httpx.Request],
) -> OrchestrationOutcomeDto[LaunchAutonomousDagRunResponseDict]:
    """Submit one launch through the method the Console launch and the scheduler both call."""

    def handler(source_request: httpx.Request) -> httpx.Response:
        captured.append(source_request)
        return httpx.Response(source_status, json=source_body, request=source_request)

    async def submit() -> OrchestrationOutcomeDto[LaunchAutonomousDagRunResponseDict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            calling = OrchestrationCalling(
                client,
                "https://orchestration.test",
                authorization=None,
                trace=None,
                session_id=None,
            )
            result = await DagRunDriverApplication(calling=calling).submit_prepared_dag_run(
                workspace_id=UUID(_WORKSPACE_ID),
                request=LaunchAutonomousDagRunRequest.model_validate(request),
            )
            return result

    return asyncio.run(submit())


def test_launch_dag_run_forwards_omitted_and_full_payloads_and_checks_replay_status() -> None:
    for fresh_status in (201, 202):
        captured_minimal: list[httpx.Request] = []
        minimal = _submit_launch(
            request=_minimal_launch_request(),
            source_status=fresh_status,
            source_body=_launch_response_payload(replayed=False, driver_status="RUNNING"),
            captured=captured_minimal,
        )
        assert minimal.status_code == fresh_status
        assert minimal.response["driverStatus"] == "RUNNING"
        assert minimal.response["replayed"] is False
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
    }
    full_reply = _launch_response_payload(replayed=True, driver_status="RUNNING")
    assert isinstance(full_reply, dict) and isinstance(full_reply["run"], dict)
    full_reply["run"] = {
        **full_reply["run"],
        "teamId": _TEAM_ID,
        "organizationId": _ORGANIZATION_ID,
        "excludedModels": ["retired-a"],
    }
    captured_full: list[httpx.Request] = []
    full = _submit_launch(
        request=full_request,
        source_status=200,
        source_body=full_reply,
        captured=captured_full,
    )
    assert full.status_code == 200
    assert full.response["replayed"] is True
    assert str(full.response["run"]["teamId"]) == _TEAM_ID
    assert str(full.response["run"]["organizationId"]) == _ORGANIZATION_ID
    assert full.response["run"]["excludedModels"] == ["retired-a"]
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
    assert forwarded_full["teamId"] == _TEAM_ID
    assert forwarded_full["organizationId"] == _ORGANIZATION_ID

    with pytest.raises(OrchestrationExcept) as mismatch:
        _submit_launch(
            request=_minimal_launch_request(),
            source_status=201,
            source_body=_launch_response_payload(replayed=True),
            captured=[],
        )
    assert (mismatch.value.status_code, mismatch.value.code) == (
        502,
        "orchestration_invalid_payload",
    )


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
        "invalid_staffing_policy": request_with_field(base, "staffingPolicy", "manual"),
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
        try:
            LaunchAutonomousDagRunRequest.model_validate(payload)
        except ValidationError:
            continue
        pytest.fail(f"accepted {case_id}")

    foreign_scopes: dict[str, tuple[str, str]] = {
        "foreign_workspace": ("00000000-0000-0000-0000-000000000099", _LOCATION_ID),
        "nil_location": (_WORKSPACE_ID, "00000000-0000-0000-0000-000000000000"),
    }
    for case_id, (workspace_id, location_id) in foreign_scopes.items():
        scope: JsonValue = {
            "workspaceId": workspace_id,
            "locationId": location_id,
            "locationRevision": 1,
            "workspaceRevision": 1,
            "locator": "hf1:loc:1:root",
        }
        captured: list[httpx.Request] = []
        with pytest.raises(OrchestrationExcept) as rejected:
            _submit_launch(
                request=request_with_field(base, "scope", scope),
                source_status=201,
                source_body=_launch_response_payload(),
                captured=captured,
            )
        assert rejected.value.status_code == 400, case_id
        assert captured == [], case_id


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
        with pytest.raises(OrchestrationExcept) as rejected:
            _submit_launch(
                request=_minimal_launch_request(),
                source_status=201,
                source_body=source_body,
                captured=[],
            )
        assert rejected.value.status_code == 502, case_id
        assert rejected.value.code == "orchestration_invalid_payload", case_id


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
        }

    captured_exclusion: list[httpx.Request] = []
    with make_client("POST", _SOURCE_RESUME_PATH, 200, {}, captured_exclusion) as client:
        refused = client.post(
            _GATEWAY_RESUME_PATH,
            json={
                "requestId": _REQUEST_ID,
                "defaultWorktreePath": _WORKTREE_PATH,
                "excludedModels": [],
            },
        )
    assert refused.status_code == 422
    assert captured_exclusion == []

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


def test_resume_preserves_deterministic_409_error_codes_and_fails_closed() -> None:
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


def test_launch_request_rejects_invalid_mcp_servers() -> None:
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
    sync_runtime_env_defaults(
        public_origin=None,
        excluded_build_root="/Volumes/256.SSD/RustBuild",
        rust_build_root=None,
        console_media_dir=None,
    )
    try:
        for case_id, bad_servers in invalid_mcp_cases:
            payload = request_with_field(_minimal_launch_request(), "mcpServers", bad_servers)
            try:
                LaunchAutonomousDagRunRequest.model_validate(payload)
            except ValidationError:
                continue
            pytest.fail(f"accepted {case_id}")
    finally:
        sync_runtime_env_defaults(
            public_origin=None,
            excluded_build_root=None,
            rust_build_root=None,
            console_media_dir=None,
        )
