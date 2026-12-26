"""Discussion outcome receipts: what passes to the Page and what never leaves the Gateway."""

from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.types.base_types import JsonObject, JsonValue
from tests.console.discussion_wire_builder import session_wire
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
) -> TestClient:
    return (
        GatewayTestClientBuilder()
        .with_local_state(tmp_path, monkeypatch=monkeypatch)
        .with_alexandria_api_url("http://127.0.0.1:8000")
        .with_handler(handler.handle_request)
        .build_client()
    )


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
        "unresolvedQuestions": empty_list,
        "evidenceReceipts": empty_list,
    }


def _sample_evidence_receipt(*, mechanical_status: str) -> JsonObject:
    return {
        "sourceId": "src-local-1",
        "issueId": "iss-1",
        "claimId": "clm-1",
        "locator": "docs/policy.md",
        "mechanicalStatus": mechanical_status,
        "contentSha256": "c" * 64,
        "modelRelation": "supports",
        "evaluatedBy": "moderator",
        "reasonCode": None,
        "verifiedAtMs": 1_764_374_408_000,
    }


def _sample_assistant_receipt(*, receipt_id: str, reason_code: str | None) -> JsonObject:
    return {
        "receiptId": receipt_id,
        "participantId": "seat-1",
        "phaseId": "phase_1_opening",
        "stepId": "step-seat-1-opening",
        "assistantIndex": 1,
        "assistantTotal": 2,
        "provider": "codex",
        "modelId": "gpt-6.1-terra",
        "status": "completed" if reason_code is None else "failed",
        "reasonCode": reason_code,
        "inputSha256": "a" * 64,
        "budgetSettled": True,
        "latencyMs": 420,
        "updatedAtMs": 1_764_374_405_000,
    }


def test_session_with_receipts_and_outcome_axes_passes_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Assistant receipts, open questions and evidence receipts reach the Page as they were sent."""
    session = session_wire(session_id="disc-upgraded")
    session["assistantReceipts"] = [
        _sample_assistant_receipt(receipt_id="rcpt-run", reason_code=None),
        _sample_assistant_receipt(receipt_id="rcpt-fail", reason_code="ASSISTANT_TIMEOUT"),
    ]
    session["outcomeAxes"] = {
        **_base_outcome_axes(),
        "unresolvedQuestions": [
            {
                "questionId": "q-1",
                "issueId": "iss-1",
                "participantId": "seat-2",
                "question": "What is the 10Y real-rate threshold?",
                "status": "unanswered",
                "reaskCount": 1,
                "reasonCode": "REASK_BUDGET_EXHAUSTED",
            }
        ],
        "evidenceReceipts": [_sample_evidence_receipt(mechanical_status="local_hash_verified")],
    }

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=status.HTTP_200_OK, json=session)

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
    ) as client:
        response = client.get("/diagnostics/console/discussions/disc-upgraded")
        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["assistantReceipts"] == session["assistantReceipts"]
        assert response.json()["outcomeAxes"] == session["outcomeAxes"]


def test_ac09_strict_redaction_rejects_leaked_assistant_report_and_invalid_enums(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC09/AC14: StrictSchemaModel(extra='forbid') rejects leaked private assistant report/privateBrief."""
    leaked_report = _sample_assistant_receipt(receipt_id="rcpt-leak-1", reason_code=None)
    leaked_report["report"] = "CONFIDENTIAL_BACKSTAGE_ANALYSIS_DO_NOT_EXPOSE"
    leaked_brief = _sample_assistant_receipt(receipt_id="rcpt-leak-2", reason_code=None)
    leaked_brief["privateBrief"] = "SECRET_PRIVATE_BRIEF"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-leak-report":
            payload = session_wire(session_id="disc-leak-report")
            payload["assistantReceipts"] = [leaked_report]
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-leak-brief":
            payload = session_wire(session_id="disc-leak-brief")
            payload["assistantReceipts"] = [leaked_brief]
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-bad-evidence":
            payload = session_wire(session_id="disc-bad-evidence")
            outcome = _base_outcome_axes()
            outcome["evidenceReceipts"] = [
                _sample_evidence_receipt(mechanical_status="truth_guaranteed")
            ]
            payload["outcomeAxes"] = outcome
            return httpx.Response(status_code=status.HTTP_200_OK, json=payload)
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
    )
    with client:
        for bad_id in ("disc-leak-report", "disc-leak-brief", "disc-bad-evidence"):
            resp = client.get(f"/diagnostics/console/discussions/{bad_id}")
            assert resp.status_code == status.HTTP_502_BAD_GATEWAY, bad_id
            assert resp.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"
            assert "CONFIDENTIAL_BACKSTAGE_ANALYSIS_DO_NOT_EXPOSE" not in resp.text
            assert "SECRET_PRIVATE_BRIEF" not in resp.text
