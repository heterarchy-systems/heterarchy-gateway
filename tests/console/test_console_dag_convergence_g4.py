"""Contract tests for G4 bounded convergence loop projection and #seq edge prompt provenance."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from fastapi import status
from pydantic import ValidationError

from app.console.schema.dag_run.console_dag_convergence_schema import (
    ConsoleDagRunConvergenceResponse,
    EdgeDispatchedPromptReceiptSchema,
)
from app.shared.types.base_types import JsonObject
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WORKSPACE_ID = "11111111-1111-4111-8111-111111111111"
_DAG_RUN_ID = "22222222-2222-4222-8222-222222222222"


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _prompt_receipt_payload(*, event_seq: int, prompt: str, attempt: int) -> JsonObject:
    return {
        "eventSeq": event_seq,
        "fromNodeId": "worker-1",
        "toNodeId": "reviewer-1",
        "senderTurnSummary": "Implemented module changes and updated schema contracts.",
        "structuredHandoffPacket": {
            "writeFiles": ["app/console/routers/dag_run/console_dag_run_routers.py"],
            "acceptanceCriteria": [
                {"id": "tests-pass", "text": "Targeted pytest suite passes cleanly"},
            ],
            "rejectionFeedback": ["Round 1: add fast-fail digest guard"] if attempt > 1 else [],
            "contextPackIds": ["ctx-alexandria-1", "ctx-codegraph-2"],
        },
        "assembledCliPrompt": prompt,
        "dispatchedPromptSha256": _sha256_hex(prompt),
        "roundOrdinal": attempt,
        "attemptOrdinal": attempt,
    }


def _canonical_convergence_payload() -> JsonObject:
    prompt_v1 = "ROUND 1 DISPATCHED CLI PROMPT"
    prompt_v2 = "ROUND 2 DISPATCHED CLI PROMPT WITH REVIEW FEEDBACK"
    return {
        "workspaceId": _WORKSPACE_ID,
        "dagRunId": _DAG_RUN_ID,
        "convergenceLoop": {
            "maxRounds": 3,
            "requireReviewerGate": True,
        },
        "rounds": [
            {
                "roundOrdinal": 1,
                "workerAttempt": 1,
                "reviewerVerdict": "REJECTED",
                "verifierOutcome": "SKIPPED_FAST_FAIL",
                "circuitTrippedKind": "NONE",
                "candidateTreeBlake3Hex": "a" * 64,
                "diffDigestHex": "b" * 64,
                "verifierSkipped": True,
                "rejectionSummary": "Missing fail-closed validation on digest mismatch",
            },
            {
                "roundOrdinal": 2,
                "workerAttempt": 2,
                "reviewerVerdict": "APPROVED",
                "verifierOutcome": "PASSED",
                "circuitTrippedKind": "NONE",
                "candidateTreeBlake3Hex": "c" * 64,
                "diffDigestHex": "d" * 64,
                "verifierSkipped": False,
                "rejectionSummary": None,
            },
        ],
        "promptReceipts": [
            _prompt_receipt_payload(event_seq=11, prompt=prompt_v1, attempt=1),
            _prompt_receipt_payload(event_seq=12, prompt=prompt_v2, attempt=2),
        ],
    }


def test_g4_convergence_projection_and_seq_prompt_receipt_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serve bounded Reviewer fast-fail rounds and verified #seq edge prompt provenance."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    convergence_payload = _canonical_convergence_payload()
    receipt_12 = _prompt_receipt_payload(
        event_seq=12,
        prompt="ROUND 2 DISPATCHED CLI PROMPT WITH REVIEW FEEDBACK",
        attempt=2,
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == (
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/convergence"
        ):
            return httpx.Response(status.HTTP_200_OK, json=convergence_payload)
        if request.method == "GET" and request.url.path == (
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/events/12/prompt-receipt"
        ):
            return httpx.Response(status.HTTP_200_OK, json=receipt_12)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        forwarded = client.get(
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/convergence",
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert forwarded.status_code == status.HTTP_403_FORBIDDEN

        conv_resp = client.get(
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/convergence"
        )
        assert conv_resp.status_code == status.HTTP_200_OK, conv_resp.text
        conv_body = conv_resp.json()
        assert conv_body["convergenceLoop"] == {"maxRounds": 3, "requireReviewerGate": True}
        assert conv_body["rounds"][0]["reviewerVerdict"] == "REJECTED"
        assert conv_body["rounds"][0]["verifierOutcome"] == "SKIPPED_FAST_FAIL"
        assert conv_body["rounds"][0]["verifierSkipped"] is True
        assert conv_body["rounds"][1]["verifierOutcome"] == "PASSED"
        assert len(conv_body["promptReceipts"]) == 2

        seq_resp = client.get(
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/events/12/prompt-receipt"
        )
        assert seq_resp.status_code == status.HTTP_200_OK, seq_resp.text
        seq_body = seq_resp.json()
        assert seq_body["eventSeq"] == 12
        assert seq_body["attemptOrdinal"] == 2
        assert seq_body["dispatchedPromptSha256"] == _sha256_hex(seq_body["assembledCliPrompt"])


def test_g4_fail_closed_on_tampered_sha256_contradictory_fast_fail_and_scope_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject prompt digest tampering, contradictory fast-fail Verifier results, and scope drift."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    tampered_receipt = _prompt_receipt_payload(
        event_seq=12,
        prompt="TAMPERED PROMPT TEXT",
        attempt=2,
    )
    tampered_receipt["dispatchedPromptSha256"] = _sha256_hex("ORIGINAL PROMPT TEXT")
    with pytest.raises(ValidationError):
        EdgeDispatchedPromptReceiptSchema.model_validate(tampered_receipt)

    contradictory_conv = _canonical_convergence_payload()
    contradictory_conv["rounds"] = [
        {
            "roundOrdinal": 1,
            "workerAttempt": 1,
            "reviewerVerdict": "REJECTED",
            "verifierOutcome": "PASSED",
            "verifierSkipped": False,
        }
    ]
    with pytest.raises(ValidationError):
        ConsoleDagRunConvergenceResponse.model_validate(contradictory_conv)

    non_monotone = _canonical_convergence_payload()
    non_monotone["rounds"] = [
        {"roundOrdinal": 2, "workerAttempt": 2},
        {"roundOrdinal": 1, "workerAttempt": 1},
    ]
    with pytest.raises(ValidationError):
        ConsoleDagRunConvergenceResponse.model_validate(non_monotone)

    foreign_conv = _canonical_convergence_payload()
    foreign_conv["dagRunId"] = "99999999-9999-4999-8999-999999999999"

    wrong_seq_receipt = _prompt_receipt_payload(
        event_seq=99,
        prompt="ACTUAL PROMPT",
        attempt=1,
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/convergence"):
            return httpx.Response(status.HTTP_200_OK, json=foreign_conv)
        if request.url.path.endswith("/prompt-receipt"):
            return httpx.Response(status.HTTP_200_OK, json=wrong_seq_receipt)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        bad_conv = client.get(
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/convergence"
        )
        assert bad_conv.status_code == status.HTTP_502_BAD_GATEWAY
        assert bad_conv.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"

        bad_seq = client.get(
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ID}/events/12/prompt-receipt"
        )
        assert bad_seq.status_code == status.HTTP_502_BAD_GATEWAY
        assert bad_seq.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"
