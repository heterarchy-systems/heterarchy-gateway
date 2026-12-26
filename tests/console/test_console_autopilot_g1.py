"""Contract tests for G1 typed DAG blueprint handoff and preflight coverage gate."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi import status
from pydantic import ValidationError

from app.console.schema.discussion.console_discussion_blueprint_schema import (
    DagBlueprintHandoffSchema,
)
from app.shared.types.base_types import JsonObject
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _valid_blueprint_payload() -> JsonObject:
    return {
        "slices": [
            {
                "sliceId": "research-spec",
                "title": "Inspect current BFF routes",
                "waveIndex": 0,
                "role": "RESEARCHER",
                "objective": "Map existing BFF endpoints without editing files",
                "writeFiles": [],
                "nodeAcceptanceCriteria": [
                    {"id": "res-map", "text": "Document current routes cleanly"}
                ],
            },
            {
                "sliceId": "worker-a",
                "title": "Implement memory routes",
                "waveIndex": 1,
                "role": "WORKER",
                "objective": "Implement G5 endpoints",
                "writeFiles": ["app/console/routers/memory/console_memory_routers.py"],
                "nodeAcceptanceCriteria": [
                    {"id": "mem-tests", "text": "Memory admission pytest passes"}
                ],
            },
            {
                "sliceId": "worker-b",
                "title": "Implement MCP registry routes",
                "waveIndex": 1,
                "role": "WORKER",
                "objective": "Implement R2 endpoints",
                "writeFiles": ["app/console/routers/mcp_registry/console_mcp_registry_routers.py"],
                "nodeAcceptanceCriteria": [
                    {"id": "mcp-tests", "text": "MCP role mount pytest passes"}
                ],
            },
            {
                "sliceId": "worker-seq",
                "title": "Wire shared router in later wave",
                "waveIndex": 2,
                "role": "WORKER",
                "objective": "Register routers cleanly",
                "writeFiles": ["app/console/routers/memory/console_memory_routers.py"],
                "nodeAcceptanceCriteria": [],
            },
        ],
        "nodeAcceptanceCriteria": {
            "worker-a": [{"id": "g5-replay", "text": "Idempotent replay verified"}],
        },
        "recommendedRoster": [
            {
                "role": "RESEARCHER",
                "provider": "agy",
                "modelId": "gemini-4-hydrogen",
                "effect": "extra",
            },
            {
                "role": "WORKER",
                "provider": "codex",
                "modelId": "gpt-6.2-luna",
                "effect": "max",
                "writeFiles": ["app/console/routers/memory/console_memory_routers.py"],
            },
            {
                "role": "REVIEWER",
                "provider": "codex",
                "modelId": "gpt-6.2-sol",
                "effect": "xhigh",
            },
        ],
        "taskLane": "deep_architecture",
        "convergenceLoop": {"maxRounds": 3, "requireReviewerGate": True},
    }


def test_g1_plan_handoff_preserves_legacy_compat_and_validates_disjoint_blueprint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accept legacy planPrompt payloads and validate typed G1 blueprints with disjoint writeFiles."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    blueprint = _valid_blueprint_payload()
    upstream_plan: list[JsonObject] = [
        {
            "sessionId": "disc-g1",
            "moderatorModel": "gpt-6.2-astra",
            "planTitle": "Wave 2 Typed Plan",
            "planPrompt": "Step 1: Execute typed slices.",
            "recommendedMode": "dag",
            "citedPaths": ["app/console/routers/memory/console_memory_routers.py"],
            "dagBlueprint": blueprint,
            "generatedAtMs": 1_700_000_005_000,
        }
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-g1/plan-handoff":
            return httpx.Response(status.HTTP_200_OK, json=upstream_plan[0])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        typed_resp = client.post("/diagnostics/console/discussions/disc-g1/plan-handoff")
        assert typed_resp.status_code == status.HTTP_200_OK, typed_resp.text
        typed_body = typed_resp.json()
        assert typed_body["planPrompt"] == "Step 1: Execute typed slices."
        assert typed_body["dagBlueprint"]["taskLane"] == "deep_architecture"
        assert len(typed_body["dagBlueprint"]["slices"]) == 4

        # Legacy payload omitting dagBlueprint stays 100% compatible.
        legacy_payload = dict(upstream_plan[0])
        legacy_payload.pop("dagBlueprint")
        upstream_plan[0] = legacy_payload
        legacy_resp = client.post("/diagnostics/console/discussions/disc-g1/plan-handoff")
        assert legacy_resp.status_code == status.HTTP_200_OK
        assert legacy_resp.json()["dagBlueprint"] is None

        # Same-wave overlapping directory/file writeFiles fails closed with 502.
        overlapping = _valid_blueprint_payload()
        slices = overlapping["slices"]
        assert isinstance(slices, list)
        worker_b = slices[2]
        assert isinstance(worker_b, dict)
        worker_b["writeFiles"] = ["app/console/routers/memory"]
        with pytest.raises(ValidationError):
            DagBlueprintHandoffSchema.model_validate(overlapping)

        bad_plan = dict(upstream_plan[0])
        bad_plan["dagBlueprint"] = overlapping
        upstream_plan[0] = bad_plan
        rejected = client.post("/diagnostics/console/discussions/disc-g1/plan-handoff")
        assert rejected.status_code == status.HTTP_502_BAD_GATEWAY
        assert rejected.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"

    # Read-only slice declaring writeFiles fails validation.
    read_only_write = _valid_blueprint_payload()
    ro_slices = read_only_write["slices"]
    assert isinstance(ro_slices, list)
    researcher_slice = ro_slices[0]
    assert isinstance(researcher_slice, dict)
    researcher_slice["writeFiles"] = ["README.md"]
    with pytest.raises(ValidationError):
        DagBlueprintHandoffSchema.model_validate(read_only_write)

    # HELPER is an accepted DAG launch slice role; schedule-only LEADER_CANDIDATE is rejected.
    helper_blueprint = _valid_blueprint_payload()
    helper_slices = helper_blueprint["slices"]
    assert isinstance(helper_slices, list)
    helper_slice = helper_slices[1]
    assert isinstance(helper_slice, dict)
    helper_slice["role"] = "HELPER"
    validated_helper = DagBlueprintHandoffSchema.model_validate(helper_blueprint)
    assert validated_helper.slices[1].role == "HELPER"

    invalid_role_blueprint = _valid_blueprint_payload()
    bad_slices = invalid_role_blueprint["slices"]
    assert isinstance(bad_slices, list)
    bad_slice = bad_slices[1]
    assert isinstance(bad_slice, dict)
    bad_slice["role"] = "LEADER_CANDIDATE"
    with pytest.raises(ValidationError):
        DagBlueprintHandoffSchema.model_validate(invalid_role_blueprint)


def test_g1_autopilot_preflight_coverage_gate_and_criteria_compiler(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detect missing 3-axis goal coverage, close via interview answers, and compile criteria."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    with GatewayTestClientBuilder().build_client() as client:
        ambiguous = client.post(
            "/diagnostics/console/autopilot/preflight-coverage",
            json={"goalPrompt": "Improve the workflow state management cleanly", "taskLane": None},
        )
        assert ambiguous.status_code == status.HTTP_200_OK, ambiguous.text
        ambiguous_body = ambiguous.json()
        assert ambiguous_body["status"] == "needs_interview"
        assert ambiguous_body["readyToLaunch"] is False
        assert ambiguous_body["missingAxes"] == [
            "modification_scope",
            "preservation_invariants",
            "acceptance_criteria",
        ]
        assert len(ambiguous_body["interviewQuestions"]) == 3

        answered = client.post(
            "/diagnostics/console/autopilot/preflight-coverage",
            json={
                "goalPrompt": "Improve the workflow state management cleanly",
                "taskLane": "deep_architecture",
                "interviewAnswers": [
                    {
                        "axis": "modification_scope",
                        "answer": "Only update app/console/routers/memory/console_memory_routers.py",
                    },
                    {
                        "axis": "preservation_invariants",
                        "answer": "Preserve backward compat for legacy discussion adr-commit callers",
                    },
                    {
                        "axis": "acceptance_criteria",
                        "answer": "Run pytest and pyrefly with 0 diagnostics",
                    },
                ],
            },
        )
        assert answered.status_code == status.HTTP_200_OK, answered.text
        answered_body = answered.json()
        assert answered_body["status"] == "complete"
        assert answered_body["readyToLaunch"] is True
        assert answered_body["missingAxes"] == []
        assert [c["id"] for c in answered_body["compiledAcceptanceCriteria"]] == [
            "scope-1",
            "invariant-1",
            "verify-1",
        ]

        # Expert skip allows launch on an implicit prompt.
        skipped = client.post(
            "/diagnostics/console/autopilot/preflight-coverage",
            json={
                "goalPrompt": "Refactor workflow helpers",
                "skipInterview": True,
                "taskLane": None,
            },
        )
        assert skipped.status_code == status.HTTP_200_OK
        assert skipped.json()["status"] == "skipped_by_expert"
        assert skipped.json()["readyToLaunch"] is True
        assert len(skipped.json()["compiledAcceptanceCriteria"]) == 1

        # Duplicate explicit acceptance criterion IDs fail closed with 422.
        dup_criteria = client.post(
            "/diagnostics/console/autopilot/preflight-coverage",
            json={
                "goalPrompt": "Update app/main.py while preserving compatibility and pytest pass",
                "explicitAcceptanceCriteria": [
                    {"id": "dup-id", "text": "First criterion"},
                    {"id": "dup-id", "text": "Second criterion"},
                ],
                "taskLane": None,
            },
        )
        assert dup_criteria.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
