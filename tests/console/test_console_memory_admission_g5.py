"""Contract tests for the Decision Inbox review of deferred DAG settlement memories."""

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
_DECISION_ID = "44444444-4444-5444-8444-444444444444"


def _stored_deferred_row() -> DagMemoryAdmissionORM:
    """Build one deferred memory, stored with a note type that no longer exists."""
    return DagMemoryAdmissionORM(
        dag_run_id=_DAG_RUN_ID,
        candidate_slug="adr-wire-contract",
        workspace_id=_WORKSPACE_ID,
        disposition="DEFERRED_TO_DECISION_INBOX",
        idempotency_key=f"dag-memory:{_DAG_RUN_ID}:adr-wire-contract",
        content_fingerprint_sha256="e" * 64,
        deferred_decision_id=_DECISION_ID,
        deferred_status="PENDING",
        rationale="Changes cross-repo BFF architecture contract; requires human approval.",
        provenance_json=json.dumps(
            {
                "dagRunId": _DAG_RUN_ID,
                "workspaceId": _WORKSPACE_ID,
                "convergedCommitOid": "a" * 40,
                "eventSeqStart": 10,
                "eventSeqEnd": 28,
                "verificationReceiptSha256": "f" * 64,
            }
        ),
        candidate_json=json.dumps(
            {
                "candidateSlug": "adr-wire-contract",
                "title": "ADR: Bounded Convergence Loop Schema",
                "targetPath": "Decisions/adr-convergence-loop.md",
                "project": "heterarchy",
                "tags": ["adr", "architecture"],
                "markdownBody": "# Context\nIntroduce ConvergenceLoopSpec contract.",
                "disposition": "DEFERRED_TO_DECISION_INBOX",
                "rationale": "Changes cross-repo BFF architecture contract.",
                "alexandriaType": "decision",
            }
        ),
        alexandria_receipt_json=None,
        created_at_ms=1_700_000_000_000,
        updated_at_ms=1_700_000_000_000,
    )


def test_deferred_memory_is_held_promoted_once_and_then_refuses_discard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stored deferred memory writes to Alexandria once, and a promoted one cannot be discarded."""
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
        gateway_app = client.app
        assert isinstance(gateway_app, FastAPI) and client.portal is not None

        async def store_deferred_row() -> None:
            database = await gateway_app.state.dishka_container.get(ConsoleDatabase)
            async with database.create_session() as session:
                session.add(_stored_deferred_row())
                await session.commit()

        client.portal.call(store_deferred_row)
        pending = client.get("/diagnostics/console/memory-admissions/pending")
        assert pending.status_code == status.HTTP_200_OK
        pending_items = pending.json()["items"]
        assert len(pending_items) == 1
        assert pending_items[0]["decisionId"] == _DECISION_ID
        assert pending_items[0]["eventSeqRange"] == "10..28"

        # Hold -> Promote -> Replay Promote -> Conflicting Discard (409).
        hold_resp = client.post(
            f"/diagnostics/console/memory-admissions/{_DECISION_ID}/decide",
            json={"action": "hold"},
        )
        assert hold_resp.status_code == status.HTTP_200_OK
        assert hold_resp.json()["deferredStatus"] == "DEFERRED_HOLD"

        promote_resp = client.post(
            f"/diagnostics/console/memory-admissions/{_DECISION_ID}/decide",
            json={
                "action": "promote_to_alexandria",
                "title": "ADR-010: Bounded Convergence Loop Schema",
            },
        )
        assert promote_resp.status_code == status.HTTP_200_OK, promote_resp.text
        promoted_body = promote_resp.json()
        assert promoted_body["deferredStatus"] == "PROMOTED"
        assert promoted_body["alexandriaReceipt"]["noteId"] == "note-1"
        assert len(alexandria_upserts) == 1
        assert alexandria_upserts[0]["upsert"] is True
        assert "idempotency_key" not in alexandria_upserts[0]
        assert f"`dagRunId`: `{_DAG_RUN_ID}`" in str(alexandria_upserts[0]["body"])
        assert promoted_body["idempotencyKey"] == f"dag-memory:{_DAG_RUN_ID}:adr-wire-contract"

        replay_promote = client.post(
            f"/diagnostics/console/memory-admissions/{_DECISION_ID}/decide",
            json={"action": "promote_to_alexandria"},
        )
        assert replay_promote.status_code == status.HTTP_200_OK
        assert replay_promote.json()["replayed"] is True
        assert len(alexandria_upserts) == 1

        bad_discard = client.post(
            f"/diagnostics/console/memory-admissions/{_DECISION_ID}/decide",
            json={"action": "discard"},
        )
        assert bad_discard.status_code == status.HTTP_409_CONFLICT
        assert bad_discard.json()["code"] == "MEMORY_DECISION_CONFLICT"

        pending_after = client.get("/diagnostics/console/memory-admissions/pending")
        assert pending_after.status_code == status.HTTP_200_OK
        assert pending_after.json()["items"] == []
