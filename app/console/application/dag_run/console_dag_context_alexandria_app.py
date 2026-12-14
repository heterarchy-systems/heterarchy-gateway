"""G3 Alexandria HYBRID brief assembler with Round-2+ hash deduplication and 1.5s fail-open."""

from __future__ import annotations

import asyncio

from fastapi import status

from app.console.application.dag_run.console_dag_context_codegraph_app import clamp_utf8_text
from app.console.schema.dag_run.console_dag_context_pack_schema import (
    AlexandriaBriefEntrySchema,
    AlexandriaBriefSliceSchema,
    ContextPackDegradedReasonSchema,
    DeliveredContextHashSchema,
)
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    optional_non_empty_str,
)
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunContextPackBudgetEnum,
    DagRunContextPackDegradedSourceEnum,
    DagRunContextPackDeliveryStatusEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue


def _empty_alexandria_slice(*, byte_budget: int, record_budget: int) -> AlexandriaBriefSliceSchema:
    """Build an empty fail-open AlexandriaBriefSliceSchema preserving budgets.

    Args:
        byte_budget: Requested maximum UTF-8 bytes for Alexandria brief.
        record_budget: Requested maximum entry count for Alexandria brief.
    Return:
        Empty validated AlexandriaBriefSliceSchema.
    """
    result = AlexandriaBriefSliceSchema(
        strategy="HYBRID",
        byteBudget=byte_budget,
        recordBudget=record_budget,
        totalBytes=0,
        entries=[],
        suppressedAlreadyDelivered=[],
        omittedContextIds=[],
        contextBriefMarkdown="",
        truncated=False,
    )
    return result


def _format_entry_summary(*, title: str, raw_sections: JsonValue) -> str:
    """Format Alexandria brief sections cleanly into compact Markdown lines.

    Args:
        title: Delivered note title.
        raw_sections: Upstream ``sections`` JSON array.
    Return:
        Compact Markdown representation of one Alexandria note.
    """
    sections = as_json_array(value=raw_sections) or []
    parts: list[str] = [f"### {title}"]
    for raw_sec in sections:
        sec_obj = as_json_object(value=raw_sec)
        if sec_obj is None:
            continue
        heading = optional_non_empty_str(value=sec_obj.get("heading"))
        text = optional_non_empty_str(value=sec_obj.get("text"))
        if heading is not None and text is not None:
            parts.append(f"**{heading}**: {text}")
        elif text is not None:
            parts.append(text)
    result = "\n".join(parts)
    return result


def _fit_entries_within_byte_budget(
    *,
    candidates: list[AlexandriaBriefEntrySchema],
    footer_line: str | None,
    byte_budget: int,
) -> tuple[list[AlexandriaBriefEntrySchema], list[str], str, bool]:
    """Retain only Alexandria entries fitting cleanly within ``byte_budget`` without false delivery.

    Args:
        candidates: Deduplicated candidate entries bounded by ``record_budget``.
        footer_line: Optional suppressed already-delivered marker line.
        byte_budget: Strict UTF-8 ceiling for the rendered brief Markdown.
    Return:
        Tuple ``(delivered_entries, overflow_ids, rendered_markdown, was_truncated)``.
    """
    footer_reserved = len(f"\n{footer_line}".encode()) if footer_line else 0
    trunc_suffix = "\n...[truncated]"
    trunc_bytes = len(trunc_suffix.encode())
    usable_footer = footer_line if footer_reserved + trunc_bytes < byte_budget else None
    reserved = (len(f"\n{usable_footer}".encode()) if usable_footer else 0) + trunc_bytes

    delivered: list[AlexandriaBriefEntrySchema] = []
    overflow_ids: list[str] = []
    used_bytes = 0
    stopped = False
    for entry in candidates:
        if stopped:
            overflow_ids.append(entry.context_id)
            continue
        sep = 1 if delivered else 0
        addition = sep + len(entry.summary_markdown.encode())
        if used_bytes + addition <= byte_budget - reserved:
            delivered.append(entry)
            used_bytes += addition
        else:
            overflow_ids.append(entry.context_id)
            stopped = True

    lines = [item.summary_markdown for item in delivered]
    if usable_footer:
        lines.append(usable_footer)
    body = "\n".join(lines)
    if overflow_ids and byte_budget >= trunc_bytes:
        body = f"{body}{trunc_suffix}" if body else trunc_suffix.lstrip("\n")
    rendered_md, clamped = clamp_utf8_text(text=body, max_bytes=byte_budget)
    return (delivered, overflow_ids, rendered_md, bool(overflow_ids) or clamped)


def _normalize_alexandria_brief_payload(
    *,
    payload_obj: JsonObject,
    previously_delivered: list[DeliveredContextHashSchema],
    byte_budget: int,
    record_budget: int,
) -> AlexandriaBriefSliceSchema:
    """Apply Gateway BFF Round-2+ hash deduplication, record cap, and per-entry byte accounting.

    Args:
        payload_obj: Decoded JSON object from Alexandria ``POST /memory/contexts/retrieval/brief``.
        previously_delivered: Previously delivered ``(contextId, contentHash)`` tuples.
        byte_budget: Strict maximum UTF-8 bytes allowed for Alexandria brief output.
        record_budget: Strict maximum entries retained in this slice.
    Return:
        Normalized, strictly bounded AlexandriaBriefSliceSchema.
    """
    prev_hashes = {item.context_id: item.content_hash for item in previously_delivered}
    suppressed_by_id: dict[str, DeliveredContextHashSchema] = {}
    for raw_sup in as_json_array(value=payload_obj.get("already_delivered")) or []:
        sup_obj = as_json_object(value=raw_sup)
        if sup_obj is None:
            continue
        ctx_id = optional_non_empty_str(value=sup_obj.get("context_id"))
        ctx_hash = optional_non_empty_str(value=sup_obj.get("content_hash"))
        if ctx_id is not None and ctx_hash is not None:
            suppressed_by_id[ctx_id] = DeliveredContextHashSchema(
                contextId=ctx_id,
                contentHash=ctx_hash,
            )

    candidate_entries: list[AlexandriaBriefEntrySchema] = []
    omitted_ids: list[str] = []
    raw_truncated = False

    for raw_entry in as_json_array(value=payload_obj.get("entries")) or []:
        entry_obj = as_json_object(value=raw_entry)
        if entry_obj is None:
            continue
        ctx_id = optional_non_empty_str(value=entry_obj.get("context_id"))
        ctx_hash = optional_non_empty_str(value=entry_obj.get("content_hash"))
        title = optional_non_empty_str(value=entry_obj.get("title")) or ctx_id
        if ctx_id is None or ctx_hash is None or title is None:
            continue
        if prev_hashes.get(ctx_id) == ctx_hash:
            suppressed_by_id[ctx_id] = DeliveredContextHashSchema(
                contextId=ctx_id,
                contentHash=ctx_hash,
            )
            continue
        if len(candidate_entries) >= record_budget:
            if ctx_id not in omitted_ids:
                omitted_ids.append(ctx_id)
            raw_truncated = True
            continue
        raw_score = entry_obj.get("score")
        score = (
            float(raw_score)
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool)
            else 0.0
        )
        delivery_status = (
            DagRunContextPackDeliveryStatusEnum.CHANGED
            if ctx_id in prev_hashes
            else DagRunContextPackDeliveryStatusEnum.NEW
        )
        summary_md = _format_entry_summary(title=title, raw_sections=entry_obj.get("sections"))
        candidate_entries.append(
            AlexandriaBriefEntrySchema(
                contextId=ctx_id,
                title=title,
                score=score,
                contentHash=ctx_hash,
                deliveryStatus=delivery_status,
                summaryMarkdown=summary_md,
                deliveredBytes=len(summary_md.encode()),
            )
        )

    for raw_om in as_json_array(value=payload_obj.get("omitted")) or []:
        om_obj = as_json_object(value=raw_om)
        if om_obj is None:
            continue
        om_id = optional_non_empty_str(value=om_obj.get("context_id"))
        if om_id is not None and om_id not in omitted_ids:
            omitted_ids.append(om_id)
            raw_truncated = True

    suppressed_list = list(suppressed_by_id.values())
    footer_line = (
        "[Already delivered unchanged: "
        + ", ".join(f"{item.context_id}@{item.content_hash[:8]}" for item in suppressed_list)
        + "]"
        if suppressed_list
        else None
    )
    delivered_entries, overflow_ids, rendered_md, byte_truncated = _fit_entries_within_byte_budget(
        candidates=candidate_entries,
        footer_line=footer_line,
        byte_budget=byte_budget,
    )
    for overflow_id in overflow_ids:
        if overflow_id not in omitted_ids:
            omitted_ids.append(overflow_id)

    result = AlexandriaBriefSliceSchema(
        strategy="HYBRID",
        byteBudget=byte_budget,
        recordBudget=record_budget,
        totalBytes=len(rendered_md.encode()),
        entries=delivered_entries,
        suppressedAlreadyDelivered=suppressed_list,
        omittedContextIds=omitted_ids,
        contextBriefMarkdown=rendered_md,
        truncated=raw_truncated or byte_truncated,
    )
    return result


async def assemble_alexandria_brief_slice(
    *,
    alexandria_calling: AlexandriaCalling | None,
    goal: str,
    project: str | None,
    workspace_id: str | None,
    previously_delivered: list[DeliveredContextHashSchema],
    byte_budget: int,
    record_budget: int,
    timeout_seconds: float,
) -> tuple[AlexandriaBriefSliceSchema, ContextPackDegradedReasonSchema | None]:
    """Fetch bounded HYBRID Alexandria brief with ``<= 1.5s`` fail-open timeout isolation.

    Args:
        alexandria_calling: Pooled Alexandria HTTP caller, or None when unavailable.
        goal: Turn objective query text.
        project: Optional project scope name.
        workspace_id: Optional workspace identifier.
        previously_delivered: Cumulative ``(contextId, contentHash)`` pairs already delivered.
        byte_budget: Maximum UTF-8 bytes allowed for Alexandria brief (<= 16,000).
        record_budget: Maximum entries allowed in Alexandria brief (<= 8).
        timeout_seconds: Fail-open execution deadline in seconds (<= 1.5).
    Return:
        Tuple ``(AlexandriaBriefSliceSchema, optional ContextPackDegradedReasonSchema)``.
    """
    empty = _empty_alexandria_slice(byte_budget=byte_budget, record_budget=record_budget)
    if alexandria_calling is None:
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.ALEXANDRIA,
                reasonCode="UPSTREAM_UNREACHABLE",
                message="Alexandria HTTP caller is not configured; slice omitted fail-open.",
            ),
        )

    cleaned_project = optional_non_empty_str(value=project)
    body: dict[str, JsonValue] = {
        "query": goal.strip()[:2_000],
        "strategy": "HYBRID",
        "limit": record_budget,
        "byte_budget": byte_budget,
        "record_budget": record_budget,
        "previously_delivered": [
            [item.context_id, item.content_hash] for item in previously_delivered
        ],
    }
    if cleaned_project is not None:
        body["project"] = cleaned_project
        body["include_scopes"] = ["PROJECT"]
    if workspace_id is not None and workspace_id.strip():
        body["workspace_id"] = workspace_id.strip()

    try:
        exchange = await asyncio.wait_for(
            alexandria_calling.retrieval_brief(
                body=body,
                timeout_seconds=timeout_seconds,
                max_response_bytes=int(DagRunContextPackBudgetEnum.MAX_ALEXANDRIA_RESPONSE_BYTES),
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.ALEXANDRIA,
                reasonCode="UPSTREAM_TIMEOUT",
                message="Alexandria retrieval/brief exceeded 1.5s fail-open deadline.",
            ),
        )
    except BaseExcept as error:
        code = (
            "UPSTREAM_TIMEOUT"
            if error.status_code == status.HTTP_504_GATEWAY_TIMEOUT or "timeout" in error.code
            else "UPSTREAM_UNREACHABLE"
        )
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.ALEXANDRIA,
                reasonCode=code,
                message=f"Alexandria retrieval/brief failed fail-open ({error.code}).",
            ),
        )

    if exchange.status_code != status.HTTP_200_OK:
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.ALEXANDRIA,
                reasonCode="UPSTREAM_UNHEALTHY",
                message=f"Alexandria retrieval/brief returned HTTP {exchange.status_code}.",
            ),
        )

    payload_obj = as_json_object(value=exchange.payload)
    if payload_obj is None:
        return (
            empty,
            ContextPackDegradedReasonSchema(
                source=DagRunContextPackDegradedSourceEnum.ALEXANDRIA,
                reasonCode="DEGRADED_RESPONSE",
                message="Alexandria retrieval/brief returned a non-object JSON payload.",
            ),
        )
    return (
        _normalize_alexandria_brief_payload(
            payload_obj=payload_obj,
            previously_delivered=previously_delivered,
            byte_budget=byte_budget,
            record_budget=record_budget,
        ),
        None,
    )
