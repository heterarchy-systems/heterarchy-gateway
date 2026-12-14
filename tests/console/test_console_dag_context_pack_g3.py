"""Contract tests for G3 TurnContextPack assembly, byte budgets, Round-2 dedup, and 1.5s fail-open."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi import status

from app.console.application.dag_run import console_dag_context_codegraph_app
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_CONTEXT_PACK_URL = "/diagnostics/console/dag-runs/context-pack"


def _make_alexandria_brief_payload(
    *,
    entries: list[JsonObject],
    already_delivered: list[JsonObject] | None = None,
    omitted: list[JsonObject] | None = None,
) -> JsonObject:
    """Build a valid Alexandria ContextBriefResponse payload."""
    brief_md = "\n\n".join(str(item.get("title", "")) for item in entries)
    return {
        "query": "Implement bounded G3 turn context pack",
        "byte_budget": 16_000,
        "record_budget": 8,
        "total_bytes": len(brief_md.encode("utf-8")),
        "estimated_tokens": max(0, len(brief_md) // 4),
        "entries": entries,
        "already_delivered": already_delivered or [],
        "omitted": omitted or [],
        "context_brief": brief_md,
    }


def _seed_test_codegraph_db(
    *,
    repo_root: Path,
    nodes: list[tuple[str, str, str, str, str, int, str]],
    edges: list[tuple[str, str, str, int]],
) -> Path:
    """Create a real SQLite ``.codegraph/codegraph.db`` fixture for G3 tests."""
    cg_dir = repo_root / ".codegraph"
    cg_dir.mkdir(parents=True, exist_ok=True)
    db_path = cg_dir / "codegraph.db"
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE nodes (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                qualified_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'python',
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL DEFAULT 1,
                start_column INTEGER NOT NULL DEFAULT 0,
                end_column INTEGER NOT NULL DEFAULT 0,
                docstring TEXT,
                signature TEXT,
                updated_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE edges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                target TEXT NOT NULL,
                kind TEXT NOT NULL,
                line INTEGER
            );
            CREATE VIRTUAL TABLE nodes_fts USING fts5(
                id,
                name,
                qualified_name,
                docstring,
                signature
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO nodes (
                id, kind, name, qualified_name, file_path, start_line, end_line, signature
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (node_id, kind, name, qname, file_path, start_line, start_line, signature)
                for node_id, kind, name, qname, file_path, start_line, signature in nodes
            ],
        )
        conn.executemany(
            "INSERT INTO edges (source, target, kind, line) VALUES (?, ?, ?, ?)",
            edges,
        )
        conn.execute(
            """
            INSERT INTO nodes_fts (id, name, qualified_name, docstring, signature)
            SELECT id, name, qualified_name, docstring, signature FROM nodes
            """
        )
        conn.commit()
    return db_path


def _brief_entry(
    *,
    context_id: str,
    title: str,
    content_hash: str,
    body_text: str,
    score: float = 0.92,
) -> JsonObject:
    return {
        "context_id": context_id,
        "title": title,
        "score": score,
        "content_hash": content_hash,
        "delivery_status": "new",
        "sections": [
            {
                "heading": "Decision",
                "text": body_text,
                "truncated": False,
                "delivered_bytes": len(body_text),
            }
        ],
    }


def test_g3_context_pack_enforces_byte_caps_and_deterministic_truncation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Truncate oversized CodeGraph & Alexandria payloads within 12,000 / 16,000 bytes and 8 records."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    repo_root = tmp_path / "repo"
    # Large real CodeGraph SQLite fixture exceeding a 900-byte slice cap cleanly truncates.
    nodes: list[tuple[str, str, str, str, str, int, str]] = [
        (
            f"func:{idx}",
            "function",
            f"handler_{idx}",
            f"app.console.dag_run.handler_{idx}",
            "app/console/routers/dag_run/console_dag_run_routers.py",
            idx + 1,
            f"(payload: str = '{'x' * 160}') -> TurnContextPackSchema",
        )
        for idx in range(12)
    ]
    nodes.extend(
        (
            f"test:{idx}",
            "function",
            f"test_slice_{idx}",
            f"tests.console.test_slice_{idx}.test_slice_{idx}",
            f"tests/console/test_slice_{idx}.py",
            1,
            "() -> None",
        )
        for idx in range(12)
    )
    edges: list[tuple[str, str, str, int]] = [
        (f"func:{idx}", f"func:{idx + 1}", "calls", idx + 10) for idx in range(11)
    ]
    edges.extend((f"test:{idx}", "func:0", "calls", idx + 20) for idx in range(12))
    _seed_test_codegraph_db(repo_root=repo_root, nodes=nodes, edges=edges)

    # 10 oversized entries exceeding recordBudget (8) and byteBudget (1,400).
    ten_entries = [
        _brief_entry(
            context_id=f"ctx-{idx}",
            title=f"ADR-{idx:02d}",
            content_hash=f"hash-{idx:02d}",
            body_text="Deterministic invariant summary " + ("k" * 240),
        )
        for idx in range(10)
    ]
    captured_bodies: list[JsonObject] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/memory/contexts/retrieval/brief":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            captured_bodies.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json=_make_alexandria_brief_payload(entries=ten_entries),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND)

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        resp = client.post(
            _CONTEXT_PACK_URL,
            json={
                "goal": "Assemble bounded G3 prompt context",
                "writeFiles": ["app/console/routers/dag_run/console_dag_run_routers.py"],
                "project": "heterarchy",
                "workspaceHostPath": str(repo_root),
                "codeGraphByteBudget": 900,
                "alexandriaByteBudget": 1_400,
                "alexandriaRecordBudget": 8,
            },
        )
        assert resp.status_code == status.HTTP_200_OK, resp.text
        pack = resp.json()
        assert pack["status"] == "complete"
        assert pack["degradedReasons"] == []
        assert len(captured_bodies) == 1
        assert captured_bodies[0]["strategy"] == "HYBRID"
        assert captured_bodies[0]["project"] == "heterarchy"
        assert captured_bodies[0]["include_scopes"] == ["PROJECT"]

        cg = pack["codeGraphSlice"]
        assert cg["byteBudget"] == 900
        assert cg["totalBytes"] <= 900
        assert cg["totalBytes"] == len(cg["renderedMarkdown"].encode("utf-8"))
        assert cg["truncated"] is True

        alex = pack["alexandriaBriefSlice"]
        assert alex["strategy"] == "HYBRID"
        assert alex["byteBudget"] == 1_400
        assert alex["totalBytes"] <= 1_400
        assert alex["totalBytes"] == len(alex["contextBriefMarkdown"].encode("utf-8"))
        assert len(alex["entries"]) <= 8
        assert alex["truncated"] is True
        delivered_ids = [entry["contextId"] for entry in alex["entries"]]
        assert set(delivered_ids).isdisjoint(set(alex["omittedContextIds"]))
        # Truncated/unseen entries MUST NOT be recorded in deliveredContextHashes.
        assert [h["contextId"] for h in pack["deliveredContextHashes"]] == delivered_ids
        assert "ctx-8" in alex["omittedContextIds"]
        assert "ctx-9" in alex["omittedContextIds"]
        assert pack["totalBytes"] == len(pack["renderedPromptSection"].encode("utf-8"))


def test_g3_round2_dedup_suppresses_unchanged_and_delivers_changed_notes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Suppress unchanged Round 2+ notes even if upstream echoes them, and mark modified hashes changed."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/memory/contexts/retrieval/brief":
            # Simulate an upstream that returns unchanged ctx-unchanged alongside changed & new.
            return httpx.Response(
                status.HTTP_200_OK,
                json=_make_alexandria_brief_payload(
                    entries=[
                        _brief_entry(
                            context_id="ctx-unchanged",
                            title="Unchanged ADR",
                            content_hash="hash-same-v1",
                            body_text="SECRET_MARKER_SHOULD_NOT_REPEAT",
                        ),
                        _brief_entry(
                            context_id="ctx-updated",
                            title="Updated CURRENT Compact",
                            content_hash="hash-updated-v2",
                            body_text="Fresh v2 norm summary",
                        ),
                        _brief_entry(
                            context_id="ctx-new",
                            title="New Finding",
                            content_hash="hash-new-v1",
                            body_text="Brand new Round 2 contract rule",
                        ),
                    ]
                ),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND)

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        resp = client.post(
            _CONTEXT_PACK_URL,
            json={
                "goal": "Round 2 convergence verification",
                "roundOrdinal": 2,
                "previouslyDelivered": [
                    {"contextId": "ctx-unchanged", "contentHash": "hash-same-v1"},
                    {"contextId": "ctx-updated", "contentHash": "hash-old-v1"},
                    {"contextId": "ctx-round1-prior", "contentHash": "hash-r1-kept"},
                ],
            },
        )
        assert resp.status_code == status.HTTP_200_OK, resp.text
        pack = resp.json()
        alex = pack["alexandriaBriefSlice"]

        assert [e["contextId"] for e in alex["entries"]] == ["ctx-updated", "ctx-new"]
        assert [e["deliveryStatus"] for e in alex["entries"]] == ["changed", "new"]
        assert alex["suppressedAlreadyDelivered"] == [
            {"contextId": "ctx-unchanged", "contentHash": "hash-same-v1"}
        ]
        assert "SECRET_MARKER_SHOULD_NOT_REPEAT" not in alex["contextBriefMarkdown"]
        assert "SECRET_MARKER_SHOULD_NOT_REPEAT" not in pack["renderedPromptSection"]
        assert "ctx-unchanged@hash-sam" in alex["contextBriefMarkdown"]
        assert {h["contextId"]: h["contentHash"] for h in pack["deliveredContextHashes"]} == {
            "ctx-unchanged": "hash-same-v1",
            "ctx-updated": "hash-updated-v2",
            "ctx-new": "hash-new-v1",
            "ctx-round1-prior": "hash-r1-kept",
        }


def test_g3_fail_open_on_upstream_timeout_and_rejects_unsafe_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return 200 degraded_empty on <=1.5s CodeGraph/Alexandria timeouts/failures and 422 invalid budgets."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    repo_root = tmp_path / "repo"
    _seed_test_codegraph_db(
        repo_root=repo_root,
        nodes=[
            (
                "fn:1",
                "function",
                "keep_me",
                "app.keep_me",
                "app/main.py",
                10,
                "() -> None",
            )
        ],
        edges=[],
    )

    async def slow_codegraph_probe(
        *,
        probe_kind: str,
        db_path: Path,
        query_tokens: tuple[str, ...],
        seed_paths: list[str],
        timeout_seconds: float,
    ) -> JsonValue | None:
        _ = probe_kind, db_path, query_tokens, seed_paths, timeout_seconds
        await asyncio.sleep(0.05)
        raise TimeoutError("simulated >1.5s codegraph timeout")

    monkeypatch.setattr(
        console_dag_context_codegraph_app,
        "_run_codegraph_sqlite_probe",
        slow_codegraph_probe,
    )

    def failing_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/memory/contexts/retrieval/brief":
            raise httpx.ConnectTimeout("simulated alexandria timeout", request=request)
        return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE)

    with GatewayTestClientBuilder().with_handler(failing_handler).build_client() as client:
        degraded = client.post(
            _CONTEXT_PACK_URL,
            json={
                "goal": "Continue safely while auxiliary stores time out",
                "writeFiles": ["app/main.py"],
                "workspaceHostPath": str(repo_root),
                "timeoutMs": 200,
            },
        )
        assert degraded.status_code == status.HTTP_200_OK, degraded.text
        body = degraded.json()
        assert body["status"] == "degraded_empty"
        assert body["codeGraphSlice"]["totalBytes"] == 0
        assert body["alexandriaBriefSlice"]["totalBytes"] == 0
        assert [(r["source"], r["reasonCode"]) for r in body["degradedReasons"]] == [
            ("codegraph", "UPSTREAM_TIMEOUT"),
            ("alexandria", "UPSTREAM_TIMEOUT"),
        ]

        # Partial CodeGraph survival: real SQLite context succeeds while affected times out -> keeps signatures!
        async def partial_timeout_codegraph(
            *,
            probe_kind: str,
            db_path: Path,
            query_tokens: tuple[str, ...],
            seed_paths: list[str],
            timeout_seconds: float,
        ) -> JsonValue | None:
            if probe_kind == "context":
                return await asyncio.wait_for(
                    asyncio.to_thread(
                        console_dag_context_codegraph_app._query_codegraph_context_sync,
                        db_path=db_path,
                        query_tokens=query_tokens,
                        seed_paths=seed_paths,
                        timeout_seconds=timeout_seconds,
                    ),
                    timeout=timeout_seconds,
                )
            raise TimeoutError("affected timed out")

        monkeypatch.setattr(
            console_dag_context_codegraph_app,
            "_run_codegraph_sqlite_probe",
            partial_timeout_codegraph,
        )
        partial = client.post(
            _CONTEXT_PACK_URL,
            json={
                "goal": "Partial codegraph survival check",
                "writeFiles": ["app/main.py"],
                "workspaceHostPath": str(repo_root),
                "previouslyDelivered": [{"contextId": "prior-keep", "contentHash": "h1"}],
                "timeoutMs": 300,
            },
        )
        assert partial.status_code == status.HTTP_200_OK, partial.text
        partial_body = partial.json()
        assert partial_body["status"] == "degraded_empty"
        assert len(partial_body["codeGraphSlice"]["signatures"]) == 1
        assert partial_body["codeGraphSlice"]["signatures"][0]["symbolName"] == "keep_me"
        assert partial_body["deliveredContextHashes"] == [
            {"contextId": "prior-keep", "contentHash": "h1"}
        ]

        # Path traversal, flag injection, and out-of-budget bounds MUST fail closed with 422.
        for bad_payload in (
            {"goal": "x", "writeFiles": ["../etc/passwd"]},
            {"goal": "x", "citedPaths": ["-rf"]},
            {"goal": "x", "timeoutMs": 1_501},
            {"goal": "x", "codeGraphByteBudget": 12_001},
            {"goal": "x", "alexandriaRecordBudget": 9},
        ):
            bad_resp = client.post(_CONTEXT_PACK_URL, json=bad_payload)
            assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                bad_payload,
                bad_resp.text,
            )
