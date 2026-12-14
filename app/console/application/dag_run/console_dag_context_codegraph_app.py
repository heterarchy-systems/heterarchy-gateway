"""G3 CodeGraph slice assembler and deterministic UTF-8 byte truncation helpers."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import sqlite3
from pathlib import Path, PurePosixPath

from app.console.schema.dag_run.console_dag_context_pack_schema import (
    CodeGraphHopRelationSchema,
    CodeGraphSignatureRecordSchema,
    CodeGraphSliceSchema,
    ContextPackDegradedReasonSchema,
)
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunContextPackBudgetEnum,
    DagRunContextPackDegradedSourceEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.utils.file_safety import is_non_symlink_directory, is_regular_non_symlink_file

type _SqliteScalar = str | int | float | bytes | None

_TRUNCATION_MARKER = "\n...[truncated]"
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def clamp_utf8_text(*, text: str, max_bytes: int) -> tuple[str, bool]:
    """Deterministically truncate text so its UTF-8 encoding never exceeds ``max_bytes``.

    Args:
        text: Candidate UTF-8 text block.
        max_bytes: Positive upper bound in UTF-8 bytes.
    Return:
        Tuple ``(clamped_text, was_truncated)`` strictly bounded by ``max_bytes``.
    """
    encoded = text.encode()
    if len(encoded) <= max_bytes:
        return (text, False)
    marker_bytes = _TRUNCATION_MARKER.encode()
    if max_bytes <= len(marker_bytes):
        prefix = encoded[:max_bytes].decode("utf-8", errors="ignore")
        return (prefix, True)
    body_budget = max_bytes - len(marker_bytes)
    prefix = encoded[:body_budget].decode("utf-8", errors="ignore").rstrip()
    candidate = f"{prefix}{_TRUNCATION_MARKER}"
    if len(candidate.encode()) > max_bytes:
        candidate = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return (candidate, True)


def _render_lines_within_budget(*, lines: list[str], byte_budget: int) -> tuple[str, bool]:
    """Render ordered Markdown lines within an exact UTF-8 byte budget.

    Args:
        lines: Ordered candidate Markdown lines.
        byte_budget: Maximum permitted UTF-8 bytes.
    Return:
        Tuple ``(rendered_markdown, was_truncated)``.
    """
    if not lines:
        return ("", False)
    marker_bytes = len(_TRUNCATION_MARKER.encode())
    kept: list[str] = []
    used_bytes = 0
    was_truncated = False
    for line in lines:
        sep = "\n" if kept else ""
        addition_bytes = len(f"{sep}{line}".encode())
        if used_bytes + addition_bytes <= byte_budget - marker_bytes:
            kept.append(line)
            used_bytes += addition_bytes
        else:
            was_truncated = True
            break
    if not was_truncated:
        joined = "\n".join(kept)
        if len(joined.encode()) <= byte_budget:
            return (joined, False)
    if not kept:
        clamped, _ = clamp_utf8_text(text=lines[0], max_bytes=byte_budget)
        return (clamped, True)
    truncated_text = f"{'\n'.join(kept)}{_TRUNCATION_MARKER}"
    clamped, _ = clamp_utf8_text(text=truncated_text, max_bytes=byte_budget)
    return (clamped, True)


def _empty_codegraph_slice(*, byte_budget: int) -> CodeGraphSliceSchema:
    """Build an empty fail-open CodeGraphSliceSchema respecting requested byte budget.

    Args:
        byte_budget: Requested maximum UTF-8 bytes for CodeGraph slice.
    Return:
        Empty validated CodeGraphSliceSchema.
    """
    result = CodeGraphSliceSchema(
        signatures=[],
        hopRelations=[],
        affectedTests=[],
        renderedMarkdown="",
        byteBudget=byte_budget,
        totalBytes=0,
        truncated=False,
    )
    return result


def _resolve_safe_codegraph_root(
    *,
    workspace_host_path: str | None,
) -> tuple[Path | None, str | None, str | None]:
    """Validate optional host path is a non-symlink directory with ``.codegraph/codegraph.db``.

    Args:
        workspace_host_path: Optional host directory path string.
    Return:
        Tuple ``(valid_root, degraded_reason_code, degraded_message)``.
    """
    if workspace_host_path is None:
        return (
            None,
            "PROJECT_SCOPE_UNAVAILABLE",
            "No verified workspace host path provided for CodeGraph slice.",
        )
    candidate = Path(workspace_host_path)
    if not candidate.is_absolute() or not is_non_symlink_directory(path=candidate):
        return (
            None,
            "PROJECT_SCOPE_UNAVAILABLE",
            "Workspace host path is absent, relative, or a symbolic link.",
        )
    index_dir = candidate / ".codegraph"
    db_file = index_dir / "codegraph.db"
    if not is_non_symlink_directory(path=index_dir) or not is_regular_non_symlink_file(
        path=db_file
    ):
        return (
            None,
            "INDEX_MISSING",
            f"CodeGraph index database not found under {candidate.name}/.codegraph.",
        )
    return (candidate, None, None)


def _as_sqlite_text(value: _SqliteScalar) -> str | None:
    """Coerce a non-empty SQLite scalar string column safely.

    Args:
        value: Raw SQLite column value.
    Return:
        Trimmed non-empty string or None.
    """
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned else None
    return None


def _as_sqlite_int(value: _SqliteScalar) -> int | None:
    """Coerce an integer SQLite column safely without treating bools as ints.

    Args:
        value: Raw SQLite column value.
    Return:
        Integer value or None.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _open_readonly_codegraph_db(*, db_path: Path, timeout_seconds: float) -> sqlite3.Connection:
    """Open ``.codegraph/codegraph.db`` in strict read-only URI mode.

    Args:
        db_path: Validated regular non-symlink SQLite database path.
        timeout_seconds: SQLite lock wait budget in seconds.
    Return:
        Opened read-only ``sqlite3.Connection``.
    """
    readonly_uri = f"{db_path.as_uri()}?mode=ro"
    return sqlite3.connect(readonly_uri, uri=True, timeout=timeout_seconds)


def _row_to_node_dict(row: tuple[_SqliteScalar, ...]) -> JsonObject | None:
    """Convert one SQLite ``nodes`` query row into a CodeGraph JSON node object.

    Args:
        row: 7-column tuple ``(id, kind, name, qualified_name, file_path, start_line, signature)``.
    Return:
        Normalized JsonObject node dict or None when required fields are absent.
    """
    if len(row) < 7:
        return None
    node_id = _as_sqlite_text(row[0])
    kind = _as_sqlite_text(row[1]) or "symbol"
    name = _as_sqlite_text(row[2])
    qualified_name = _as_sqlite_text(row[3]) or name
    file_path = _as_sqlite_text(row[4])
    start_line = _as_sqlite_int(row[5]) or 1
    signature = _as_sqlite_text(row[6]) or "()"
    if node_id is None or name is None or file_path is None:
        return None
    return {
        "id": node_id,
        "kind": kind,
        "name": name,
        "qualifiedName": qualified_name or name,
        "filePath": file_path,
        "startLine": max(1, start_line),
        "signature": signature,
    }


def _query_codegraph_context_sync(
    *,
    db_path: Path,
    query_tokens: tuple[str, ...],
    seed_paths: list[str],
    timeout_seconds: float,
) -> JsonValue:
    """Query bounded symbols and 1-hop semantic edges directly from ``codegraph.db``.

    Args:
        db_path: Validated regular non-symlink SQLite database path.
        query_tokens: Safe alphanumeric FTS search tokens.
        seed_paths: Workspace-relative seed file paths prioritized first.
        timeout_seconds: SQLite read timeout in seconds.
    Return:
        JsonObject containing bounded ``nodes`` and ``edges`` lists.
    """
    max_sigs = int(DagRunContextPackBudgetEnum.MAX_SIGNATURES_PER_SEED)
    max_hops = int(DagRunContextPackBudgetEnum.MAX_HOP_RELATIONS)
    candidate_limit = max_sigs * 2
    nodes: list[JsonValue] = []
    seen_ids: set[str] = set()
    seed_node_ids: set[str] = set()

    with contextlib.closing(
        _open_readonly_codegraph_db(db_path=db_path, timeout_seconds=timeout_seconds)
    ) as conn:
        if seed_paths:
            seed_sql = (
                "SELECT id, kind, name, qualified_name, file_path, start_line, signature "
                "FROM nodes "
                "WHERE file_path IN (SELECT value FROM json_each(?)) AND kind != 'import' "
                "ORDER BY CASE WHEN kind = 'file' THEN 1 ELSE 0 END ASC, "
                "file_path ASC, start_line ASC, id ASC LIMIT ?"
            )
            seed_params = (json.dumps(seed_paths), candidate_limit)
            for row in conn.execute(seed_sql, seed_params).fetchall():
                node_obj = _row_to_node_dict(row)
                if node_obj is None:
                    continue
                node_id = str(node_obj["id"])
                if node_id not in seen_ids:
                    seen_ids.add(node_id)
                    seed_node_ids.add(node_id)
                    nodes.append(node_obj)

        remaining = candidate_limit - len(nodes)
        if remaining > 0 and query_tokens:
            has_fts = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = 'nodes_fts'"
            ).fetchone()
            if has_fts is not None:
                fts_match = " OR ".join(f'"{tok}"' for tok in query_tokens)
                fts_sql = (
                    "SELECT n.id, n.kind, n.name, n.qualified_name, n.file_path, "
                    "n.start_line, n.signature FROM nodes AS n "
                    "JOIN nodes_fts AS f ON f.id = n.id "
                    "WHERE nodes_fts MATCH ? AND n.kind != 'import' "
                    "ORDER BY bm25(nodes_fts), n.file_path ASC, n.start_line ASC LIMIT ?"
                )
                for row in conn.execute(fts_sql, (fts_match, remaining + len(seen_ids))).fetchall():
                    node_obj = _row_to_node_dict(row)
                    if node_obj is None:
                        continue
                    node_id = str(node_obj["id"])
                    if node_id not in seen_ids:
                        seen_ids.add(node_id)
                        nodes.append(node_obj)
                    if len(nodes) >= candidate_limit:
                        break

        edges: list[JsonValue] = []
        if seen_ids:
            ordered_ids_json = json.dumps(sorted(seen_ids)[:candidate_limit])
            edge_sql = (
                "SELECT src.id, src.qualified_name, src.file_path, "
                "tgt.id, tgt.qualified_name, tgt.file_path, COALESCE(e.line, 0) "
                "FROM edges AS e "
                "JOIN nodes AS src ON src.id = e.source "
                "JOIN nodes AS tgt ON tgt.id = e.target "
                "WHERE e.kind IN ('calls', 'extends', 'instantiates', 'references') "
                "AND ("
                "  e.source IN (SELECT value FROM json_each(?)) "
                "  OR e.target IN (SELECT value FROM json_each(?))"
                ") "
                "ORDER BY e.id ASC LIMIT ?"
            )
            edge_params = (ordered_ids_json, ordered_ids_json, max_hops)
            for row in conn.execute(edge_sql, edge_params).fetchall():
                src_id = _as_sqlite_text(row[0])
                src_qname = _as_sqlite_text(row[1]) or src_id
                src_file = _as_sqlite_text(row[2]) or ""
                tgt_id = _as_sqlite_text(row[3])
                tgt_qname = _as_sqlite_text(row[4]) or tgt_id
                tgt_file = _as_sqlite_text(row[5]) or ""
                line_num = _as_sqlite_int(row[6]) or 0
                if src_id is None or tgt_id is None or src_qname is None or tgt_qname is None:
                    continue
                direction = (
                    "caller"
                    if tgt_id in seed_node_ids and src_id not in seed_node_ids
                    else "callee"
                )
                edges.append(
                    {
                        "source": src_id,
                        "target": tgt_id,
                        "sourceQualifiedName": src_qname,
                        "sourceFilePath": src_file,
                        "targetQualifiedName": tgt_qname,
                        "targetFilePath": tgt_file,
                        "direction": direction,
                        "line": max(0, line_num),
                    }
                )
    return {"nodes": nodes, "edges": edges}


def _query_codegraph_affected_sync(
    *,
    db_path: Path,
    seed_paths: list[str],
    timeout_seconds: float,
) -> JsonValue:
    """Query minimal affected test file paths directly from ``codegraph.db`` edges.

    Args:
        db_path: Validated regular non-symlink SQLite database path.
        seed_paths: Workspace-relative seed paths being modified or cited.
        timeout_seconds: SQLite read timeout in seconds.
    Return:
        JsonObject containing bounded ``affectedTests`` file path list.
    """
    if not seed_paths:
        return {"affectedTests": []}
    max_tests = int(DagRunContextPackBudgetEnum.MAX_AFFECTED_TESTS)
    affected_sql = (
        "SELECT DISTINCT src.file_path "
        "FROM edges AS e "
        "JOIN nodes AS src ON src.id = e.source "
        "JOIN nodes AS tgt ON tgt.id = e.target "
        "WHERE tgt.file_path IN (SELECT value FROM json_each(?)) "
        "AND src.file_path != tgt.file_path "
        "AND ("
        "  src.file_path LIKE 'tests/%/test\\_%' ESCAPE '\\' "
        "  OR src.file_path LIKE 'tests/test\\_%' ESCAPE '\\' "
        "  OR src.file_path LIKE '%/test\\_%' ESCAPE '\\' "
        "  OR src.file_path LIKE '%\\_test.%' ESCAPE '\\' "
        "  OR src.file_path LIKE '%.test.%' "
        "  OR src.file_path LIKE '%.spec.%'"
        ") "
        "AND e.kind IN ('calls', 'imports', 'references', 'instantiates', 'extends') "
        "ORDER BY src.file_path ASC LIMIT ?"
    )
    affected_tests: list[JsonValue] = []
    with contextlib.closing(
        _open_readonly_codegraph_db(db_path=db_path, timeout_seconds=timeout_seconds)
    ) as conn:
        for row in conn.execute(affected_sql, (json.dumps(seed_paths), max_tests)).fetchall():
            file_path = _as_sqlite_text(row[0])
            if file_path is not None and file_path not in affected_tests:
                affected_tests.append(file_path)
    return {"affectedTests": affected_tests}


async def _run_codegraph_sqlite_probe(
    *,
    probe_kind: str,
    db_path: Path,
    query_tokens: tuple[str, ...],
    seed_paths: list[str],
    timeout_seconds: float,
) -> JsonValue | None:
    """Execute one bounded non-blocking read-only SQLite CodeGraph sub-probe.

    Args:
        probe_kind: Sub-probe identifier (``"context"`` or ``"affected"``).
        db_path: Validated regular non-symlink ``.codegraph/codegraph.db`` path.
        query_tokens: Safe FTS search tokens for ``"context"`` probe.
        seed_paths: Workspace-relative seed file paths.
        timeout_seconds: Fail-open execution timeout budget in seconds.
    Return:
        Normalized JsonObject payload on success.
    """
    if probe_kind == "context":
        return await asyncio.wait_for(
            asyncio.to_thread(
                _query_codegraph_context_sync,
                db_path=db_path,
                query_tokens=query_tokens,
                seed_paths=seed_paths,
                timeout_seconds=timeout_seconds,
            ),
            timeout=timeout_seconds,
        )
    if probe_kind == "affected":
        return await asyncio.wait_for(
            asyncio.to_thread(
                _query_codegraph_affected_sync,
                db_path=db_path,
                seed_paths=seed_paths,
                timeout_seconds=timeout_seconds,
            ),
            timeout=timeout_seconds,
        )
    return None


def _build_codegraph_search_tokens(*, goal: str, seed_paths: list[str]) -> tuple[str, ...]:
    """Derive concise alphanumeric FTS5 tokens from seed filenames and goal keywords.

    Args:
        goal: Turn objective text.
        seed_paths: Deduplicated workspace-relative writeFiles and citedPaths.
    Return:
        Tuple of safe identifier tokens suitable for quoted FTS5 OR queries.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for rel_path in seed_paths[:6]:
        for match in _FTS_TOKEN_RE.findall(PurePosixPath(rel_path).stem):
            if len(match) >= 2 and match not in seen:
                seen.add(match)
                tokens.append(match)
    for match in _FTS_TOKEN_RE.findall(goal):
        if len(match) >= 3 and match not in seen:
            seen.add(match)
            tokens.append(match)
        if len(tokens) >= 8:
            break
    return tuple(tokens[:8])


def _parse_codegraph_nodes(
    *,
    context_obj: JsonObject,
    seed_set: set[str],
) -> tuple[list[CodeGraphSignatureRecordSchema], dict[str, tuple[str, str]]]:
    """Extract sorted symbol signatures and lookup map from CodeGraph JSON ``nodes``.

    Args:
        context_obj: Parsed CodeGraph ``context`` JSON object.
        seed_set: Normalized writeFiles/citedPaths prioritized first.
    Return:
        Tuple ``(ordered_signatures, node_lookup_by_id)``.
    """
    node_lookup: dict[str, tuple[str, str]] = {}
    prioritized: list[CodeGraphSignatureRecordSchema] = []
    secondary: list[CodeGraphSignatureRecordSchema] = []
    raw_nodes = as_json_array(value=context_obj.get("nodes")) or []
    for raw_node in raw_nodes:
        node = as_json_object(value=raw_node)
        if node is None:
            continue
        node_id = optional_non_empty_str(value=node.get("id"))
        name = optional_non_empty_str(value=node.get("name"))
        file_path = optional_non_empty_str(value=node.get("filePath"))
        if name is None or file_path is None:
            continue
        qualified_name = optional_non_empty_str(value=node.get("qualifiedName")) or name
        if node_id is not None:
            node_lookup[node_id] = (qualified_name, file_path)
        kind = optional_non_empty_str(value=node.get("kind")) or "symbol"
        start_line = optional_strict_int(value=node.get("startLine")) or 1
        signature_text = (optional_non_empty_str(value=node.get("signature")) or "()").replace(
            "\n", " "
        )
        sig_digest = hashlib.sha256(f"{qualified_name}:{signature_text}".encode()).hexdigest()
        record = CodeGraphSignatureRecordSchema(
            symbolName=name,
            qualifiedName=qualified_name,
            kind=kind,
            filePath=file_path,
            startLine=max(1, start_line),
            signature=signature_text[:280],
            symbolDigest=sig_digest[:16],
        )
        if file_path in seed_set or any(file_path.endswith(seed) for seed in seed_set):
            prioritized.append(record)
        else:
            secondary.append(record)
    max_sigs = int(DagRunContextPackBudgetEnum.MAX_SIGNATURES_PER_SEED)
    combined = [*prioritized, *secondary][:max_sigs]
    return (combined, node_lookup)


def _parse_codegraph_hops(
    *,
    context_obj: JsonObject,
    node_lookup: dict[str, tuple[str, str]],
) -> list[CodeGraphHopRelationSchema]:
    """Extract bounded 1-hop caller/callee relationships from CodeGraph ``edges``.

    Args:
        context_obj: Parsed CodeGraph ``context`` JSON object.
        node_lookup: Node ID to ``(qualified_name, file_path)`` index.
    Return:
        Bounded list of CodeGraphHopRelationSchema entries.
    """
    relations: list[CodeGraphHopRelationSchema] = []
    max_hops = int(DagRunContextPackBudgetEnum.MAX_HOP_RELATIONS)
    raw_edges = as_json_array(value=context_obj.get("edges")) or []
    for raw_edge in raw_edges:
        edge = as_json_object(value=raw_edge)
        if edge is None:
            continue
        source_id = optional_non_empty_str(value=edge.get("source"))
        target_id = optional_non_empty_str(value=edge.get("target"))
        if source_id is None or target_id is None:
            continue
        source_info = node_lookup.get(source_id)
        target_info = node_lookup.get(target_id)
        fallback_src_name = optional_non_empty_str(value=edge.get("sourceQualifiedName"))
        fallback_tgt_name = optional_non_empty_str(value=edge.get("targetQualifiedName"))
        if source_info is None and target_info is None and fallback_src_name is None:
            continue
        fallback_src_file = optional_non_empty_str(value=edge.get("sourceFilePath")) or ""
        src_name, src_file = (
            source_info
            if source_info is not None
            else (fallback_src_name or source_id, fallback_src_file)
        )
        tgt_name, _ = (
            target_info if target_info is not None else (fallback_tgt_name or target_id, "")
        )
        raw_direction = optional_non_empty_str(value=edge.get("direction"))
        direction = raw_direction if raw_direction in ("caller", "callee") else "callee"
        line_num = optional_strict_int(value=edge.get("line")) or 0
        relations.append(
            CodeGraphHopRelationSchema(
                direction=direction,
                symbolName=src_name,
                targetName=tgt_name,
                filePath=src_file,
                line=max(0, line_num),
            )
        )
        if len(relations) >= max_hops:
            break
    return relations


def _parse_affected_tests(*, affected_payload: JsonValue | None) -> list[str]:
    """Extract deduplicated minimal affected test paths from ``codegraph affected -j``.

    Args:
        affected_payload: Decoded JSON value returned by ``codegraph affected -j``.
    Return:
        Bounded ordered list of affected test file paths.
    """
    affected_obj = as_json_object(value=affected_payload)
    if affected_obj is None:
        return []
    raw_tests = as_json_array(value=affected_obj.get("affectedTests")) or []
    max_tests = int(DagRunContextPackBudgetEnum.MAX_AFFECTED_TESTS)
    collected: list[str] = []
    for item in raw_tests:
        cleaned = optional_non_empty_str(value=item)
        if cleaned is not None and cleaned not in collected:
            collected.append(cleaned)
        if len(collected) >= max_tests:
            break
    return collected


def _build_codegraph_markdown_lines(
    *,
    signatures: list[CodeGraphSignatureRecordSchema],
    hop_relations: list[CodeGraphHopRelationSchema],
    affected_tests: list[str],
) -> list[str]:
    """Format signatures, 1-hop edges, and affected tests into deterministic Markdown lines.

    Args:
        signatures: Ordered CodeGraph symbol signatures.
        hop_relations: Bounded 1-hop caller/callee edges.
        affected_tests: Affected test targets.
    Return:
        Ordered list of Markdown lines ready for byte-budgeted rendering.
    """
    lines: list[str] = []
    if signatures:
        lines.append("### CodeGraph Signatures")
        for sig in signatures:
            lines.append(
                f"- `{sig.qualified_name}{sig.signature}` ({sig.kind}, {sig.file_path}:{sig.start_line})"
            )
    if hop_relations:
        lines.append("### CodeGraph 1-Hop Relations")
        for rel in hop_relations:
            loc = f" @ {rel.file_path}:{rel.line}" if rel.file_path else ""
            lines.append(f"- `{rel.symbol_name}` -> `{rel.target_name}`{loc}")
    if affected_tests:
        lines.append("### Affected Tests")
        for test_path in affected_tests:
            lines.append(f"- `{test_path}`")
    return lines


def _unpack_codegraph_outcome(
    *,
    outcome: JsonValue | BaseException | None,
) -> tuple[JsonValue | None, str | None]:
    """Classify one CodeGraph SQLite sub-probe outcome into payload or degraded reason code.

    Args:
        outcome: Return value or raised exception captured by ``asyncio.gather``.
    Return:
        Tuple ``(decoded_payload_or_none, reason_code_or_none)``.
    """
    if isinstance(outcome, TimeoutError):
        return (None, "UPSTREAM_TIMEOUT")
    if isinstance(outcome, (OSError, sqlite3.Error)):
        return (None, "UPSTREAM_UNREACHABLE")
    if isinstance(outcome, BaseException):
        raise outcome
    return (outcome, None)


async def assemble_codegraph_slice(
    *,
    goal: str,
    seed_paths: list[str],
    workspace_host_path: str | None,
    byte_budget: int,
    timeout_seconds: float,
) -> tuple[CodeGraphSliceSchema, ContextPackDegradedReasonSchema | None]:
    """Assemble bounded CodeGraph symbols/callers/tests with strict ``<= 1.5s`` fail-open.

    Args:
        goal: Turn objective string.
        seed_paths: Relative writeFiles and citedPaths seeds.
        workspace_host_path: Optional host path containing ``.codegraph/codegraph.db``.
        byte_budget: Maximum UTF-8 bytes allowed for the CodeGraph slice (<= 12,000).
        timeout_seconds: Fail-open execution deadline in seconds (<= 1.5).
    Return:
        Tuple ``(CodeGraphSliceSchema, optional ContextPackDegradedReasonSchema)``.
    """
    empty = _empty_codegraph_slice(byte_budget=byte_budget)
    root_path, reason_code, reason_msg = await asyncio.to_thread(
        _resolve_safe_codegraph_root,
        workspace_host_path=workspace_host_path,
    )
    if root_path is None:
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.CODEGRAPH,
                reasonCode=reason_code or "PROJECT_SCOPE_UNAVAILABLE",
                message=reason_msg or "Workspace host path unavailable.",
            ),
        )

    db_path = root_path / ".codegraph" / "codegraph.db"
    query_tokens = _build_codegraph_search_tokens(goal=goal, seed_paths=seed_paths)
    if seed_paths:
        ctx_outcome, aff_outcome = await asyncio.gather(
            _run_codegraph_sqlite_probe(
                probe_kind="context",
                db_path=db_path,
                query_tokens=query_tokens,
                seed_paths=seed_paths,
                timeout_seconds=timeout_seconds,
            ),
            _run_codegraph_sqlite_probe(
                probe_kind="affected",
                db_path=db_path,
                query_tokens=query_tokens,
                seed_paths=seed_paths,
                timeout_seconds=timeout_seconds,
            ),
            return_exceptions=True,
        )
        context_payload, ctx_err = _unpack_codegraph_outcome(outcome=ctx_outcome)
        affected_payload, aff_err = _unpack_codegraph_outcome(outcome=aff_outcome)
    else:
        ctx_outcome = (
            await asyncio.gather(
                _run_codegraph_sqlite_probe(
                    probe_kind="context",
                    db_path=db_path,
                    query_tokens=query_tokens,
                    seed_paths=seed_paths,
                    timeout_seconds=timeout_seconds,
                ),
                return_exceptions=True,
            )
        )[0]
        context_payload, ctx_err = _unpack_codegraph_outcome(outcome=ctx_outcome)
        affected_payload, aff_err = (None, None)

    context_obj = as_json_object(value=context_payload)
    affected_tests = _parse_affected_tests(affected_payload=affected_payload)
    partial_reason = (
        ContextPackDegradedReasonSchema(
            source=DagRunContextPackDegradedSourceEnum.CODEGRAPH,
            reasonCode=ctx_err or aff_err or "UPSTREAM_UNREACHABLE",
            message="One CodeGraph sub-probe timed out or failed fail-open; partial slice kept.",
        )
        if ctx_err is not None or aff_err is not None
        else None
    )
    if context_obj is None and not affected_tests and affected_payload is None:
        return (
            empty,
            partial_reason
            or ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.CODEGRAPH,
                reasonCode="UPSTREAM_UNREACHABLE",
                message="CodeGraph returned empty or unreadable JSON output.",
            ),
        )

    seed_set = set(seed_paths)
    signatures: list[CodeGraphSignatureRecordSchema] = []
    node_lookup: dict[str, tuple[str, str]] = {}
    hop_relations: list[CodeGraphHopRelationSchema] = []
    if context_obj is not None:
        signatures, node_lookup = _parse_codegraph_nodes(
            context_obj=context_obj,
            seed_set=seed_set,
        )
        hop_relations = _parse_codegraph_hops(context_obj=context_obj, node_lookup=node_lookup)
    lines = _build_codegraph_markdown_lines(
        signatures=signatures,
        hop_relations=hop_relations,
        affected_tests=affected_tests,
    )
    rendered, was_truncated = _render_lines_within_budget(lines=lines, byte_budget=byte_budget)
    slice_obj = CodeGraphSliceSchema(
        signatures=signatures,
        hopRelations=hop_relations,
        affectedTests=affected_tests,
        renderedMarkdown=rendered,
        byteBudget=byte_budget,
        totalBytes=len(rendered.encode()),
        truncated=was_truncated,
    )
    return (slice_obj, partial_reason)
