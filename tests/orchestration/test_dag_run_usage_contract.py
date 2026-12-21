from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from app.orchestration.application.dag_run.usage.dag_run_usage_app import parse_dag_run_usage

WORKSPACE_ID = UUID("11111111-1111-4111-8111-111111111111")
DAG_RUN_ID = UUID("22222222-2222-4222-8222-222222222222")
SNAPSHOT_ID = UUID("33333333-3333-4333-8333-333333333333")


def usage_payload() -> dict[str, JsonValue]:
    return {
        "workspaceId": str(WORKSPACE_ID),
        "dagRunId": str(DAG_RUN_ID),
        "snapshotCount": 2,
        "scannedSnapshotCount": 1,
        "unavailableSnapshotCount": 0,
        "usageReceiptCount": 1,
        "receipts": [
            {
                "snapshotId": str(SNAPSHOT_ID),
                "observedResultCaptured": True,
                "usageReceiptCaptured": True,
                "inputTokens": 10,
                "cachedInputTokens": 4,
                "outputTokens": 3,
            }
        ],
        "totals": {
            "inputTokens": 10,
            "inputReceiptCount": 1,
            "cachedInputTokens": 4,
            "cachedInputReceiptCount": 1,
            "outputTokens": 3,
            "outputReceiptCount": 1,
        },
        "currentContextUsage": {
            "threadId": "provider-thread",
            "turnId": "provider-turn",
            "lastTotalTokens": 40,
            "modelContextWindow": 100,
            "observedAtMs": 7,
        },
    }


def test_usage_parser_preserves_partial_coverage_and_context() -> None:
    parsed = parse_dag_run_usage(
        usage_payload(),
        expected_workspace_id=WORKSPACE_ID,
        expected_dag_run_id=DAG_RUN_ID,
    )

    assert parsed.snapshot_count == 2
    assert parsed.scanned_snapshot_count == 1
    assert parsed.totals.input_tokens.total == 10
    assert parsed.totals.input_tokens.receipt_count == 1
    assert parsed.totals.cached_input_tokens.total == 4
    assert parsed.totals.output_tokens.total == 3
    assert parsed.current_context_usage is not None
    assert parsed.current_context_usage.last_total_tokens == 40


def test_usage_parser_rejects_mismatched_total_and_receipt_count() -> None:
    mismatched = usage_payload()
    mismatched["totals"] = {
        "inputTokens": None,
        "inputReceiptCount": 1,
        "cachedInputTokens": None,
        "cachedInputReceiptCount": 0,
        "outputTokens": None,
        "outputReceiptCount": 0,
    }
    with pytest.raises(ValidationError):
        parse_dag_run_usage(
            mismatched,
            expected_workspace_id=WORKSPACE_ID,
            expected_dag_run_id=DAG_RUN_ID,
        )


def test_usage_parser_rejects_cross_scope_and_invalid_cache_totals() -> None:
    payload = usage_payload()
    payload["workspaceId"] = UUID("44444444-4444-4444-8444-444444444444")
    with pytest.raises(ValueError):
        parse_dag_run_usage(
            payload,
            expected_workspace_id=WORKSPACE_ID,
            expected_dag_run_id=DAG_RUN_ID,
        )

    invalid = usage_payload()
    receipts = invalid["receipts"]
    if isinstance(receipts, list) and isinstance(receipts[0], dict):
        receipts[0]["cachedInputTokens"] = 11
    with pytest.raises(ValidationError):
        parse_dag_run_usage(
            invalid,
            expected_workspace_id=WORKSPACE_ID,
            expected_dag_run_id=DAG_RUN_ID,
        )
