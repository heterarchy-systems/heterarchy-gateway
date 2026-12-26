"""Contract tests for G5 DAG settlement memory admissions and Decision Inbox promotion."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, status

from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_memory_orm import DagMemoryAdmissionORM
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WORKSPACE_ID = "11111111-1111-4111-8111-111111111111"
_DAG_RUN_ID = "33333333-3333-4333-8333-333333333333"
_COMMIT_OID = "a" * 40
_VERIFICATION_HASH = "f" * 64


def _settlement_payload(
    *, auto_body: str = "## Regression Guard\nVerified CAS retry."
) -> JsonObject:
    return {
        "provenance": {
            "dagRunId": _DAG_RUN_ID,
            "workspaceId": _WORKSPACE_ID,
            "convergedCommitOid": _COMMIT_OID,
            "eventSeqStart": 10,
            "eventSeqEnd": 28,
            "verificationReceiptSha256": _VERIFICATION_HASH,
        },
        "candidates": [
            {
                "candidateSlug": "cas-retry-lesson",
                "title": "CAS Retry Exhaustion Lesson",
                "targetPath": "Lessons/cas-retry-lesson.md",
                "project": "heterarchy",
                "tags": ["regression", "redis"],
                "markdownBody": auto_body,
                "disposition": "ADMITTED_AUTO",
                "rationale": "Recurring verification bug fix worth persisting automatically.",
                "alexandriaType": "implementation_history",
            },
            {
                "candidateSlug": "adr-wire-contract",
                "title": "ADR: Bounded Convergence Loop Schema",
                "targetPath": "Decisions/adr-convergence-loop.md",
                "project": "heterarchy",
                "tags": ["adr", "architecture"],
                "markdownBody": "# Context\nIntroduce ConvergenceLoopSpec contract.",
                "disposition": "DEFERRED_TO_DECISION_INBOX",
                "rationale": "Changes cross-repo BFF architecture contract; requires human approval.",
                "alexandriaType": "implementation_history",
            },
            {
                "candidateSlug": "typo-lint-log",
                "title": "Unused import cleanup log",
                "targetPath": "Scratch/typo.md",
                "tags": [],
                "markdownBody": "Removed unused F401 import.",
                "disposition": "REJECTED_EPHEMERAL",
                "rationale": "One-off lint cleanup with zero durable architectural value.",
            },
        ],
    }


def test_g5_three_tier_admission_idempotent_replay_conflict_and_inbox_promotion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce deterministic idempotency_key, conflict 409, zero ephemeral writes, and promotion."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    alexandria_upserts: list[JsonObject] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/obsidian/notes/update":
            raw: JsonValue = json.loads(request.content.decode("utf-8"))
            assert isinstance(raw, dict)
            alexandria_upserts.append(raw)
            note_path = str(raw["path"])
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "operation": "upsert",
                    "note": {
                        "id": f"note-{len(alexandria_upserts)}",
                        "path": note_path,
                        "content_hash": f"hash-{len(alexandria_upserts)}",
                        "wikilink": f"[[{note_path.removesuffix('.md')}]]",
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        admit_url = (
            f"/diagnostics/console/workspaces/{_WORKSPACE_ID}"
            f"/dag-runs/{_DAG_RUN_ID}/memory-admissions"
        )
        unknown_type = _settlement_payload()
        candidates = unknown_type["candidates"]
        assert isinstance(candidates, list) and isinstance(candidates[0], dict)
        candidates[0]["alexandriaType"] = "decision"
        refused = client.post(admit_url, json=unknown_type)
        assert refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert alexandria_upserts == []

        first = client.post(admit_url, json=_settlement_payload())
        assert first.status_code == status.HTTP_200_OK, first.text
        first_body = first.json()
        receipts = {item["candidateSlug"]: item for item in first_body["receipts"]}

        # 1. ADMITTED_AUTO wrote to Alexandria with a provenance block and kept its deterministic key.
        assert len(alexandria_upserts) == 1
        auto_upsert = alexandria_upserts[0]
        assert auto_upsert["upsert"] is True
        assert "idempotency_key" not in auto_upsert
        assert (
            receipts["cas-retry-lesson"]["idempotencyKey"]
            == f"dag-memory:{_DAG_RUN_ID}:cas-retry-lesson"
        )
        assert f"`dagRunId`: `{_DAG_RUN_ID}`" in str(auto_upsert["body"])
        assert "10..28" in str(auto_upsert["body"])
        assert receipts["cas-retry-lesson"]["alexandriaReceipt"]["noteId"] == "note-1"
        assert receipts["cas-retry-lesson"]["replayed"] is False

        # 2. DEFERRED_TO_DECISION_INBOX staged without Alexandria call.
        deferred = receipts["adr-wire-contract"]
        assert deferred["alexandriaReceipt"] is None
        assert deferred["deferredStatus"] == "PENDING"
        decision_id = deferred["deferredDecisionId"]
        assert isinstance(decision_id, str) and decision_id

        # 3. REJECTED_EPHEMERAL recorded rationale only with zero Alexandria calls.
        rejected = receipts["typo-lint-log"]
        assert rejected["alexandriaReceipt"] is None
        assert rejected["deferredDecisionId"] is None
        assert "One-off lint cleanup" in rejected["rationale"]

        # 4. Exact replay returns replayed=True with ZERO extra Alexandria writes.
        replay = client.post(admit_url, json=_settlement_payload())
        assert replay.status_code == status.HTTP_200_OK, replay.text
        assert all(item["replayed"] is True for item in replay.json()["receipts"])
        assert len(alexandria_upserts) == 1

        # 5. Conflicting mutation on same (dagRunId, candidateSlug) fails closed with 409.
        conflict = client.post(
            admit_url,
            json=_settlement_payload(auto_body="Conflicting rewritten lesson"),
        )
        assert conflict.status_code == status.HTTP_409_CONFLICT
        assert conflict.json()["code"] == "MEMORY_ADMISSION_CONFLICT"

        # 6. Pending Decision Inbox lists deferred candidate with provenance, also when the
        # row was stored with a note type that requests no longer accept.
        async def store_retired_note_type() -> None:
            database = await gateway_app.state.dishka_container.get(ConsoleDatabase)
            async with database.create_session() as session:
                row = await session.get(DagMemoryAdmissionORM, (_DAG_RUN_ID, "adr-wire-contract"))
                assert row is not None
                stored = json.loads(row.candidate_json)
                row.candidate_json = json.dumps(stored | {"alexandriaType": "decision"})
                await session.commit()

        gateway_app = client.app
        assert isinstance(gateway_app, FastAPI) and client.portal is not None
        client.portal.call(store_retired_note_type)
        pending = client.get("/diagnostics/console/memory-admissions/pending")
        assert pending.status_code == status.HTTP_200_OK
        pending_items = pending.json()["items"]
        assert len(pending_items) == 1
        assert pending_items[0]["decisionId"] == decision_id
        assert pending_items[0]["eventSeqRange"] == "10..28"

        # 7. Hold -> Promote -> Replay Promote -> Conflicting Discard (409).
        hold_resp = client.post(
            f"/diagnostics/console/memory-admissions/{decision_id}/decide",
            json={"action": "hold"},
        )
        assert hold_resp.status_code == status.HTTP_200_OK
        assert hold_resp.json()["deferredStatus"] == "DEFERRED_HOLD"

        promote_resp = client.post(
            f"/diagnostics/console/memory-admissions/{decision_id}/decide",
            json={
                "action": "promote_to_alexandria",
                "title": "ADR-010: Bounded Convergence Loop Schema",
            },
        )
        assert promote_resp.status_code == status.HTTP_200_OK, promote_resp.text
        promoted_body = promote_resp.json()
        assert promoted_body["deferredStatus"] == "PROMOTED"
        assert promoted_body["alexandriaReceipt"]["noteId"] == "note-2"
        assert len(alexandria_upserts) == 2
        assert alexandria_upserts[1]["upsert"] is True
        assert "idempotency_key" not in alexandria_upserts[1]
        assert promoted_body["idempotencyKey"] == f"dag-memory:{_DAG_RUN_ID}:adr-wire-contract"

        replay_promote = client.post(
            f"/diagnostics/console/memory-admissions/{decision_id}/decide",
            json={"action": "promote_to_alexandria"},
        )
        assert replay_promote.status_code == status.HTTP_200_OK
        assert replay_promote.json()["replayed"] is True
        assert len(alexandria_upserts) == 2

        bad_discard = client.post(
            f"/diagnostics/console/memory-admissions/{decision_id}/decide",
            json={"action": "discard"},
        )
        assert bad_discard.status_code == status.HTTP_409_CONFLICT
        assert bad_discard.json()["code"] == "MEMORY_DECISION_CONFLICT"

        pending_after = client.get("/diagnostics/console/memory-admissions/pending")
        assert pending_after.status_code == status.HTTP_200_OK
        assert pending_after.json()["items"] == []
