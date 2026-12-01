"""P6 Gateway contract lockstep, redaction, and 409 resume passthrough tests (AC04, AC09, AC14-AC16)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.console.schema.discussion.console_discussion_multiparty_schema import (
    DiscussionAssistantReceiptSchema,
)
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
    db_name: str,
) -> TestClient:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    return (
        GatewayTestClientBuilder()
        .with_database_url(f"sqlite+aiosqlite:///{tmp_path / db_name}")
        .with_alexandria_api_url("http://127.0.0.1:8000")
        .with_handler(handler.handle_request)
        .build_client()
    )


def _base_session_payload(*, session_id: str) -> JsonObject:
    empty_list: list[JsonValue] = []
    return {
        "sessionId": session_id,
        "requestId": f"req-{session_id}",
        "title": "P6 Contract Session",
        "goal": "Verify lockstep receipts, evidence verification, and prompt bundle fork",
        "presetId": "standard-debate",
        "harnessVersion": "2026.11.2",
        "status": "completed",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": {
            "a": {
                "id": "gpt-6.1-terra",
                "label": "Debater A",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
            },
            "moderator": {
                "id": "gemini-4-neon",
                "label": "Moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
            },
            "b": {
                "id": "gpt-6.1-terra",
                "label": "Debater B",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
            },
        },
        "attachedSkills": empty_list,
        "enableWebSearch": True,
        "roundCounter": 2,
        "maxRounds": 4,
        "steps": empty_list,
        "activeStep": None,
        "turns": empty_list,
        "liveEvents": empty_list,
        "unavailableMessage": None,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 3,
        "startedAtMs": 1_764_374_400_000,
        "stepStartedAtMs": None,
        "createdAtMs": 1_764_374_400_000,
        "updatedAtMs": 1_764_374_410_000,
    }


def _base_outcome_axes() -> JsonObject:
    empty_list: list[JsonValue] = []
    return {
        "terminationAxis": "converged",
        "issueOutcomes": empty_list,
        "participationCompleteness": {
            "complete": True,
            "requiredTotal": 4,
            "requiredCompleted": 4,
            "missing": empty_list,
        },
        "evidenceStatus": "source_verified",
        "unreviewedIssueIds": empty_list,
    }


def _sample_assistant_receipt(
    *,
    receipt_id: str = "rcpt-1",
    assistant_index: int = 1,
    status_value: str = "completed",
    reason_code: str | None = None,
    budget_settled: bool = True,
    latency_ms: int | None = 420,
) -> JsonObject:
    return {
        "receiptId": receipt_id,
        "participantId": "seat-1",
        "phaseId": "phase_1_opening",
        "stepId": "step-seat-1-opening",
        "assistantIndex": assistant_index,
        "assistantTotal": 2,
        "provider": "codex",
        "modelId": "gpt-6.1-terra",
        "status": status_value,
        "reasonCode": reason_code,
        "inputSha256": "a" * 64,
        "budgetSettled": budget_settled,
        "latencyMs": latency_ms,
        "updatedAtMs": 1_764_374_405_000,
    }


def test_p6_legacy_and_upgraded_payloads_and_fork_prompt_bundle_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC04/AC14/AC15/AC16: Legacy & upgraded payloads validate; Fork forwards applyCurrentPromptBundle."""
    recorded_fork_bodies: list[JsonObject] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-legacy":
            legacy = _base_session_payload(session_id="disc-legacy")
            # Intentionally omit assistantReceipts and omit unresolvedQuestions/evidenceReceipts on outcomeAxes.
            legacy["outcomeAxes"] = _base_outcome_axes()
            return httpx.Response(status_code=status.HTTP_200_OK, json=legacy)

        if request.method == "GET" and request.url.path == "/v1/discussions/disc-upgraded":
            upgraded = _base_session_payload(session_id="disc-upgraded")
            upgraded["assistantReceipts"] = [
                _sample_assistant_receipt(
                    receipt_id="rcpt-run",
                    assistant_index=1,
                    status_value="completed",
                    budget_settled=True,
                    latency_ms=315,
                ),
                {
                    # Minimal receipt omitting optional reasonCode/budgetSettled/latencyMs to verify normalization.
                    "receiptId": "rcpt-skip",
                    "participantId": "seat-2",
                    "phaseId": "phase_1_opening",
                    "stepId": "step-seat-2-opening",
                    "assistantIndex": 2,
                    "assistantTotal": 2,
                    "provider": "agy",
                    "modelId": "gemini-4-hydrogen",
                    "status": "skipped",
                    "inputSha256": "b" * 64,
                    "updatedAtMs": 1_764_374_406_000,
                },
                _sample_assistant_receipt(
                    receipt_id="rcpt-fail",
                    assistant_index=1,
                    status_value="failed",
                    reason_code="ASSISTANT_TIMEOUT",
                    budget_settled=True,
                    latency_ms=10_000,
                ),
                _sample_assistant_receipt(
                    receipt_id="rcpt-cancel",
                    assistant_index=2,
                    status_value="cancelled",
                    reason_code="SESSION_STOPPED",
                    budget_settled=True,
                    latency_ms=None,
                ),
            ]
            outcome = _base_outcome_axes()
            outcome["unresolvedQuestions"] = [
                {
                    "questionId": "q-1",
                    "issueId": "iss-1",
                    "participantId": "seat-2",
                    "question": "What is the 10Y real-rate threshold?",
                    "status": "unanswered",
                    "reaskCount": 1,
                    "reasonCode": "REASK_BUDGET_EXHAUSTED",
                },
                {
                    "questionId": "q-2",
                    "issueId": "iss-1",
                    "participantId": "seat-1",
                    "question": "Does liquidity tightening lag by 2 quarters?",
                    "status": "partial",
                    "reaskCount": 1,
                },
            ]
            outcome["evidenceReceipts"] = [
                {
                    "sourceId": "src-local-1",
                    "issueId": "iss-1",
                    "claimId": "clm-1",
                    "locator": "docs/policy.md",
                    "mechanicalStatus": "local_hash_verified",
                    "contentSha256": "c" * 64,
                    "modelRelation": "supports",
                    "evaluatedBy": "moderator",
                    "reasonCode": None,
                    "verifiedAtMs": 1_764_374_408_000,
                },
                {
                    "sourceId": "src-claim-2",
                    "locator": "unverified-memory",
                    "mechanicalStatus": "unverified_claim",
                    "modelRelation": "insufficient",
                },
                {
                    "sourceId": "src-url-3",
                    "issueId": "iss-2",
                    "claimId": None,
                    "locator": "https://example.org/report",
                    "mechanicalStatus": "reference_valid",
                    "contentSha256": None,
                    "modelRelation": "contradicts",
                    "evaluatedBy": "seat-1",
                    "reasonCode": "URL_SYNTAX_ONLY",
                    "verifiedAtMs": 1_764_374_409_000,
                },
                {
                    "sourceId": "src-miss-4",
                    "locator": "missing/file.md",
                    "mechanicalStatus": "fetch_or_match_failed",
                    "reasonCode": "FILE_NOT_FOUND",
                },
            ]
            upgraded["outcomeAxes"] = outcome
            return httpx.Response(status_code=status.HTTP_200_OK, json=upgraded)

        if request.method == "POST" and request.url.path == "/v1/discussions/disc-legacy/fork":
            decoded: JsonValue = json.loads(request.content.decode("utf-8"))
            if isinstance(decoded, dict):
                recorded_fork_bodies.append(decoded)
            forked = _base_session_payload(session_id="disc-forked-1")
            forked["parentSessionId"] = "disc-legacy"
            forked["forkedFromTurnSeq"] = 2
            forked["branchLabel"] = "Rebundle"
            return httpx.Response(status_code=status.HTTP_201_CREATED, json=forked)

        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
        db_name="p6_lockstep.db",
    )
    with client:
        legacy_resp = client.get("/diagnostics/console/discussions/disc-legacy")
        assert legacy_resp.status_code == status.HTTP_200_OK
        legacy_json = legacy_resp.json()
        assert legacy_json["assistantReceipts"] == []
        assert legacy_json["outcomeAxes"]["unresolvedQuestions"] == []
        assert legacy_json["outcomeAxes"]["evidenceReceipts"] == []

        upgraded_resp = client.get("/diagnostics/console/discussions/disc-upgraded")
        assert upgraded_resp.status_code == status.HTTP_200_OK
        upgraded_json = upgraded_resp.json()
        assert len(upgraded_json["assistantReceipts"]) == 4
        assert upgraded_json["assistantReceipts"][0]["status"] == "completed"
        assert upgraded_json["assistantReceipts"][1]["status"] == "skipped"
        assert upgraded_json["assistantReceipts"][1]["budgetSettled"] is False
        assert upgraded_json["assistantReceipts"][1]["reasonCode"] is None
        assert upgraded_json["assistantReceipts"][2]["reasonCode"] == "ASSISTANT_TIMEOUT"
        assert upgraded_json["assistantReceipts"][3]["status"] == "cancelled"

        axes = upgraded_json["outcomeAxes"]
        assert len(axes["unresolvedQuestions"]) == 2
        assert axes["unresolvedQuestions"][0]["reaskCount"] == 1
        assert axes["unresolvedQuestions"][1]["reasonCode"] is None
        assert len(axes["evidenceReceipts"]) == 4
        assert axes["evidenceReceipts"][0]["mechanicalStatus"] == "local_hash_verified"
        assert axes["evidenceReceipts"][0]["modelRelation"] == "supports"
        assert axes["evidenceReceipts"][1]["mechanicalStatus"] == "unverified_claim"
        assert axes["evidenceReceipts"][2]["mechanicalStatus"] == "reference_valid"
        assert axes["evidenceReceipts"][3]["mechanicalStatus"] == "fetch_or_match_failed"

        # Fork with explicit applyCurrentPromptBundle=True forwards the camelCase flag.
        fork_upgrade = client.post(
            "/diagnostics/console/discussions/disc-legacy/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "Rebundle",
                "applyCurrentPromptBundle": True,
            },
        )
        assert fork_upgrade.status_code == status.HTTP_201_CREATED
        assert len(recorded_fork_bodies) == 1
        assert recorded_fork_bodies[0]["applyCurrentPromptBundle"] is True

        # Fork omitting applyCurrentPromptBundle defaults to False.
        fork_default = client.post(
            "/diagnostics/console/discussions/disc-legacy/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "KeepLegacy",
            },
        )
        assert fork_default.status_code == status.HTTP_201_CREATED
        assert len(recorded_fork_bodies) == 2
        assert recorded_fork_bodies[1]["applyCurrentPromptBundle"] is False

        # Strict bool rejects string coercion on applyCurrentPromptBundle without upstream mutation.
        fork_bad_type = client.post(
            "/diagnostics/console/discussions/disc-legacy/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "BadFlag",
                "applyCurrentPromptBundle": "true",
            },
        )
        assert fork_bad_type.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert len(recorded_fork_bodies) == 2


def test_ac09_strict_redaction_rejects_leaked_assistant_report_and_invalid_enums(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC09/AC14: StrictSchemaModel(extra='forbid') rejects leaked private assistant report/privateBrief."""
    leaked_report = _sample_assistant_receipt(receipt_id="rcpt-leak-1")
    leaked_report["report"] = "CONFIDENTIAL_BACKSTAGE_ANALYSIS_DO_NOT_EXPOSE"
    with pytest.raises(ValidationError):
        DiscussionAssistantReceiptSchema.model_validate(leaked_report)

    leaked_brief = _sample_assistant_receipt(receipt_id="rcpt-leak-2")
    leaked_brief["privateBrief"] = "SECRET_PRIVATE_BRIEF"
    with pytest.raises(ValidationError):
        DiscussionAssistantReceiptSchema.model_validate(leaked_brief)

    out_of_range_slot = _sample_assistant_receipt(receipt_id="rcpt-slot-4", assistant_index=4)
    with pytest.raises(ValidationError):
        DiscussionAssistantReceiptSchema.model_validate(out_of_range_slot)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-leak-report":
            payload = _base_session_payload(session_id="disc-leak-report")
            payload["assistantReceipts"] = [leaked_report]
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-leak-brief":
            payload = _base_session_payload(session_id="disc-leak-brief")
            payload["assistantReceipts"] = [leaked_brief]
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-bad-evidence":
            payload = _base_session_payload(session_id="disc-bad-evidence")
            outcome = _base_outcome_axes()
            outcome["evidenceReceipts"] = [
                {
                    "sourceId": "src-bogus",
                    "locator": "docs/a.md",
                    "mechanicalStatus": "truth_guaranteed",
                }
            ]
            payload["outcomeAxes"] = outcome
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
        db_name="ac09_redaction.db",
    )
    with client:
        for bad_id in ("disc-leak-report", "disc-leak-brief", "disc-bad-evidence"):
            resp = client.get(f"/diagnostics/console/discussions/{bad_id}")
            assert resp.status_code == status.HTTP_502_BAD_GATEWAY, bad_id
            assert resp.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"
            assert "CONFIDENTIAL_BACKSTAGE_ANALYSIS_DO_NOT_EXPOSE" not in resp.text
            assert "SECRET_PRIVATE_BRIEF" not in resp.text


def test_ac04_resume_409_incompatibility_codes_pass_through_intact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC04: Gateway preserves HTTP 409 and exact incompatibility code/message from Orchestration resume."""
    cases: dict[str, tuple[str, str]] = {
        "disc-corrupt": (
            "CORRUPT_PROMPT_SNAPSHOT",
            "Frozen prompt snapshot checksum mismatch; fork with applyCurrentPromptBundle.",
        ),
        "disc-unsupported": (
            "UNSUPPORTED_PROMPT_BUNDLE",
            "Saved session uses an unsupported prompt bundle version; fork to a new branch instead.",
        ),
        "disc-unreproducible": (
            "UNREPRODUCIBLE_SESSION_INPUT",
            "Legacy session turns lack step attribution; fork to a new branch instead.",
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.startswith("/v1/discussions/"):
            parts = request.url.path.strip("/").split("/")
            if len(parts) == 4 and parts[3] == "resume" and parts[2] in cases:
                err_code, err_message = cases[parts[2]]
                return httpx.Response(
                    status_code=status.HTTP_409_CONFLICT,
                    json={
                        "code": err_code,
                        "message": err_message,
                        "retryable": False,
                    },
                )
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
        db_name="ac04_resume_409.db",
    )
    with client:
        for sid, (expected_code, expected_message) in cases.items():
            resp = client.post(f"/diagnostics/console/discussions/{sid}/resume")
            assert resp.status_code == status.HTTP_409_CONFLICT
            body = resp.json()
            assert body["code"] == expected_code
            assert body["message"] == expected_message
            assert body["retryable"] is False
