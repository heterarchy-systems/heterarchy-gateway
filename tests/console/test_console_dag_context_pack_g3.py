"""Contract tests for G3 TurnContextPack assembly, byte budgets, Round-2 dedup, and 1.5s fail-open."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi import status
from pydantic import ValidationError

from app.console.application.dag_run import console_dag_context_codegraph_app
from app.console.application.dag_run.console_dag_context_pack_app import (
    ConsoleDagRunContextPackApplication,
)
from app.console.schema.dag_run.console_dag_context_pack_schema import (
    AssembleTurnContextPackRequest,
    ConsoleLaunchContextPackOptionsSchema,
    TurnContextPackSchema,
)
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.types.base_types import JsonObject, JsonValue


def _assemble_pack(
    *,
    handler: Callable[[httpx.Request], httpx.Response],
    goal: str,
    workspace_host_path: str | None,
    options: JsonObject,
) -> TurnContextPackSchema:
    """Assemble one context pack from the options that a DAG launch accepts."""
    parsed = ConsoleLaunchContextPackOptionsSchema.model_validate(options)

    async def run() -> TurnContextPackSchema:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await ConsoleDagRunContextPackApplication(
                alexandria_calling=AlexandriaCalling(
                    client=client, base_url="https://alexandria.test"
                )
            ).assemble_context_pack(
                request=AssembleTurnContextPackRequest(
                    goal=goal,
                    writeFiles=parsed.write_files,
                    citedPaths=parsed.cited_paths,
                    workspaceId=None,
                    project=parsed.project,
                    workspaceHostPath=workspace_host_path,
                    previouslyDelivered=parsed.previously_delivered,
                    codeGraphByteBudget=parsed.code_graph_byte_budget,
                    alexandriaByteBudget=parsed.alexandria_byte_budget,
                    alexandriaRecordBudget=parsed.alexandria_record_budget,
                    timeoutMs=parsed.timeout_ms,
                )
            )

    return asyncio.run(run())


def _make_alexandria_brief_payload(
    *,
    entries: list[JsonObject],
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
        "already_delivered": [],
        "omitted": [],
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
) -> None:
    """Truncate oversized CodeGraph & Alexandria payloads within 12,000 / 16,000 bytes and 8 records."""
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

    pack = _assemble_pack(
        handler=handler,
        goal="Assemble bounded G3 prompt context",
        workspace_host_path=str(repo_root),
        options={
            "writeFiles": ["app/console/routers/dag_run/console_dag_run_routers.py"],
            "project": "heterarchy",
            "codeGraphByteBudget": 900,
            "alexandriaByteBudget": 1_400,
            "alexandriaRecordBudget": 8,
        },
    )
    assert pack.status == "complete"
    assert pack.degraded_reasons == []
    assert len(captured_bodies) == 1
    assert captured_bodies[0]["strategy"] == "HYBRID"
    assert captured_bodies[0]["project"] == "heterarchy"
    assert captured_bodies[0]["include_scopes"] == ["PROJECT"]

    cg = pack.code_graph_slice
    assert cg.byte_budget == 900
    assert cg.total_bytes <= 900
    assert cg.total_bytes == len(cg.rendered_markdown.encode("utf-8"))
    assert cg.truncated is True

    alex = pack.alexandria_brief_slice
    assert alex.strategy == "HYBRID"
    assert alex.byte_budget == 1_400
    assert alex.total_bytes <= 1_400
    assert alex.total_bytes == len(alex.context_brief_markdown.encode("utf-8"))
    assert len(alex.entries) <= 8
    assert alex.truncated is True
    delivered_ids = [entry.context_id for entry in alex.entries]
    assert set(delivered_ids).isdisjoint(set(alex.omitted_context_ids))
    # Truncated/unseen entries MUST NOT be recorded in deliveredContextHashes.
    assert [h.context_id for h in pack.delivered_context_hashes] == delivered_ids
    assert "ctx-8" in alex.omitted_context_ids
    assert "ctx-9" in alex.omitted_context_ids
    assert pack.total_bytes == len(pack.rendered_prompt_section.encode("utf-8"))


def test_g3_round2_dedup_suppresses_unchanged_and_delivers_changed_notes() -> None:
    """Suppress unchanged Round 2+ notes even if upstream echoes them, and mark modified hashes changed."""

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

    pack = _assemble_pack(
        handler=handler,
        goal="Round 2 convergence verification",
        workspace_host_path=None,
        options={
            "previouslyDelivered": [
                {"contextId": "ctx-unchanged", "contentHash": "hash-same-v1"},
                {"contextId": "ctx-updated", "contentHash": "hash-old-v1"},
                {"contextId": "ctx-round1-prior", "contentHash": "hash-r1-kept"},
            ],
        },
    )
    alex = pack.alexandria_brief_slice

    assert [e.context_id for e in alex.entries] == ["ctx-updated", "ctx-new"]
    assert [e.delivery_status for e in alex.entries] == ["changed", "new"]
    assert [(h.context_id, h.content_hash) for h in alex.suppressed_already_delivered] == [
        ("ctx-unchanged", "hash-same-v1")
    ]
    assert "SECRET_MARKER_SHOULD_NOT_REPEAT" not in alex.context_brief_markdown
    assert "SECRET_MARKER_SHOULD_NOT_REPEAT" not in pack.rendered_prompt_section
    assert "ctx-unchanged@hash-sam" in alex.context_brief_markdown
    assert {h.context_id: h.content_hash for h in pack.delivered_context_hashes} == {
        "ctx-unchanged": "hash-same-v1",
        "ctx-updated": "hash-updated-v2",
        "ctx-new": "hash-new-v1",
        "ctx-round1-prior": "hash-r1-kept",
    }


def test_g3_fail_open_on_upstream_timeout_and_rejects_unsafe_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return degraded_empty on CodeGraph/Alexandria timeouts and refuse unsafe launch options."""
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

    degraded = _assemble_pack(
        handler=failing_handler,
        goal="Continue safely while auxiliary stores time out",
        workspace_host_path=str(repo_root),
        options={"writeFiles": ["app/main.py"], "timeoutMs": 200},
    )
    assert degraded.status == "degraded_empty"
    assert degraded.code_graph_slice.total_bytes == 0
    assert degraded.alexandria_brief_slice.total_bytes == 0
    assert [(r.source, r.reason_code) for r in degraded.degraded_reasons] == [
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
    partial = _assemble_pack(
        handler=failing_handler,
        goal="Partial codegraph survival check",
        workspace_host_path=str(repo_root),
        options={
            "writeFiles": ["app/main.py"],
            "previouslyDelivered": [{"contextId": "prior-keep", "contentHash": "h1"}],
            "timeoutMs": 300,
        },
    )
    assert partial.status == "degraded_empty"
    assert [s.symbol_name for s in partial.code_graph_slice.signatures] == ["keep_me"]
    assert [(h.context_id, h.content_hash) for h in partial.delivered_context_hashes] == [
        ("prior-keep", "h1")
    ]

    # Path traversal, flag injection, and out-of-budget bounds MUST fail closed.
    bad_options: tuple[JsonObject, ...] = (
        {"writeFiles": ["../etc/passwd"]},
        {"citedPaths": ["-rf"]},
        {"timeoutMs": 1_501},
        {"codeGraphByteBudget": 12_001},
        {"alexandriaRecordBudget": 9},
    )
    for options in bad_options:
        with pytest.raises(ValidationError):
            ConsoleLaunchContextPackOptionsSchema.model_validate(options)
