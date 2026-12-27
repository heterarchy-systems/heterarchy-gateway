"""Application service for the Decision Inbox review of deferred DAG settlement memories."""

from uuid import UUID, uuid5

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.memory.console_alexandria_upsert_app import (
    upsert_verified_alexandria_note,
)
from app.console.database.console_memory_orm import DagMemoryAdmissionORM
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.discussion.console_discussion_schema import DiscussionAdrReceiptSchema
from app.console.schema.memory.console_dag_memory_schema import (
    DagMemoryAdmissionReceiptSchema,
    DecideDeferredMemoryRequest,
    DeferredMemoryDecisionItem,
    MemoryProvenanceSchema,
    PendingMemoryAdmissionsResponse,
    StoredDagMemoryCandidateSchema,
)
from app.console.utils.discussion_request_validation_utils import normalize_adr_vault_path
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_memory_enums import (
    ConsoleMemoryBudgetEnum,
    MemoryAdmissionDispositionEnum,
    MemoryDeferredDecisionActionEnum,
    MemoryDeferredResolutionStatusEnum,
)
from app.shared.types.base_types import JsonValue

_MEMORY_DECISION_NAMESPACE = UUID("6e2b4b54-8a9a-4f35-a3f8-c74a66a9c101")


def _build_decision_id(*, dag_run_id: UUID, candidate_slug: str) -> str:
    """Derive deterministic Decision Inbox UUIDv5 for one deferred settlement memory candidate.

    Args:
        dag_run_id: Canonical settled DAG-run UUID.
        candidate_slug: Unique memory candidate slug.
    Return:
        Canonical UUIDv5 string.
    """
    result = str(uuid5(_MEMORY_DECISION_NAMESPACE, f"{dag_run_id}:{candidate_slug}"))
    return result


def _event_seq_range(*, provenance: MemoryProvenanceSchema) -> str:
    """Format inclusive #seq provenance window string.

    Args:
        provenance: Validated run provenance metadata.
    Return:
        Formatted range string ``<eventSeqStart>..<eventSeqEnd>``.
    """
    result = f"{provenance.event_seq_start}..{provenance.event_seq_end}"
    return result


def _compose_provenance_markdown(
    *,
    markdown_body: str,
    provenance: MemoryProvenanceSchema,
) -> str:
    """Ensure persisted Alexandria note body records immutable DAG provenance coordinates.

    Args:
        markdown_body: Candidate or operator-edited Markdown content.
        provenance: Validated run, commit, #seq range, and verification hash provenance.
    Return:
        Markdown body annotated with deterministic provenance lines when absent.
    """
    seq_range = _event_seq_range(provenance=provenance)
    marker = f"`dagRunId`: `{provenance.dag_run_id}`"
    if marker in markdown_body:
        return markdown_body
    footer = (
        "\n\n<!-- DAG-MEMORY-PROVENANCE:START -->\n"
        f"- `dagRunId`: `{provenance.dag_run_id}`\n"
        f"- `convergedCommitOid`: `{provenance.converged_commit_oid}`\n"
        f"- `eventSeqRange`: `{seq_range}`\n"
        f"- `verificationReceiptSha256`: `{provenance.verification_receipt_sha256}`\n"
        "<!-- DAG-MEMORY-PROVENANCE:END -->\n"
    )
    result = f"{markdown_body.rstrip()}{footer}"
    return result


def _build_alexandria_body(
    *,
    title: str,
    target_path: str,
    project: str | None,
    tags: list[str],
    markdown_body: str,
    alexandria_type: str,
    provenance: MemoryProvenanceSchema,
) -> dict[str, JsonValue]:
    """Construct verified ``ObsidianWriteNoteRequest`` body for Alexandria upsert.

    Args:
        title: Validated note title.
        target_path: Validated Vault-relative ``.md`` path.
        project: Optional Alexandria project slug.
        tags: Normalized tag list.
        markdown_body: Markdown note content.
        alexandria_type: Alexandria note category string.
        provenance: Settled run provenance metadata.
    Return:
        Dictionary ready for ``upsert_verified_alexandria_note``.
    """
    clean_title = title.strip()
    clean_body = markdown_body.strip()
    if not clean_title or not clean_body:
        raise console_bad_request_error("Memory candidate title and markdownBody must be non-empty")
    normalized_path = normalize_adr_vault_path(raw_path=target_path)
    clean_project = project.strip() if project is not None and project.strip() else None
    clean_tags: list[JsonValue] = [tag.strip() for tag in tags if tag.strip()]
    enriched_body = _compose_provenance_markdown(
        markdown_body=clean_body,
        provenance=provenance,
    )
    return {
        "title": clean_title,
        "body": enriched_body,
        "alexandria_type": alexandria_type,
        "match_by": "path",
        "path": normalized_path,
        "project": clean_project,
        "tags": clean_tags,
        "status": "active",
        "source": "agent",
        "upsert": True,
    }


def _row_to_receipt(
    *,
    row: DagMemoryAdmissionORM,
    replayed: bool,
) -> DagMemoryAdmissionReceiptSchema:
    """Convert one persisted DagMemoryAdmissionORM row into an immutable wire receipt.

    Args:
        row: Persisted database record.
        replayed: True when served from an existing matching row.
    Return:
        Validated DagMemoryAdmissionReceiptSchema.
    """
    provenance = MemoryProvenanceSchema.model_validate_json(row.provenance_json)
    alexandria_receipt = (
        DiscussionAdrReceiptSchema.model_validate_json(row.alexandria_receipt_json)
        if row.alexandria_receipt_json is not None
        else None
    )
    result = DagMemoryAdmissionReceiptSchema(
        candidateSlug=row.candidate_slug,
        disposition=MemoryAdmissionDispositionEnum(row.disposition),
        idempotencyKey=row.idempotency_key,
        rationale=row.rationale,
        provenance=provenance,
        eventSeqRange=_event_seq_range(provenance=provenance),
        alexandriaReceipt=alexandria_receipt,
        deferredDecisionId=row.deferred_decision_id,
        deferredStatus=(
            MemoryDeferredResolutionStatusEnum(row.deferred_status)
            if row.deferred_status is not None
            else None
        ),
        replayed=replayed,
    )
    return result


def _row_to_deferred_item(*, row: DagMemoryAdmissionORM) -> DeferredMemoryDecisionItem:
    """Project one DEFERRED_TO_DECISION_INBOX ORM row onto a Decision Inbox item.

    Args:
        row: Persisted DagMemoryAdmissionORM staged row.
    Return:
        Validated DeferredMemoryDecisionItem.
    """
    provenance = MemoryProvenanceSchema.model_validate_json(row.provenance_json)
    candidate = StoredDagMemoryCandidateSchema.model_validate_json(row.candidate_json)
    decision_id = row.deferred_decision_id or _build_decision_id(
        dag_run_id=provenance.dag_run_id,
        candidate_slug=row.candidate_slug,
    )
    status_val = row.deferred_status or MemoryDeferredResolutionStatusEnum.PENDING.value
    result = DeferredMemoryDecisionItem(
        decisionId=decision_id,
        dagRunId=provenance.dag_run_id,
        workspaceId=provenance.workspace_id,
        candidateSlug=row.candidate_slug,
        title=candidate.title,
        targetPath=normalize_adr_vault_path(raw_path=candidate.target_path),
        tags=candidate.tags,
        markdownBody=candidate.markdown_body,
        rationale=row.rationale,
        idempotencyKey=row.idempotency_key,
        provenance=provenance,
        eventSeqRange=_event_seq_range(provenance=provenance),
        status=MemoryDeferredResolutionStatusEnum(status_val),
        createdAtMs=row.created_at_ms,
        updatedAtMs=row.updated_at_ms,
    )
    return result


async def _apply_deferred_decision(
    *,
    session: AsyncSession,
    alexandria_calling: AlexandriaCalling,
    row: DagMemoryAdmissionORM,
    request: DecideDeferredMemoryRequest,
) -> DagMemoryAdmissionReceiptSchema:
    """Transition a staged Decision Inbox memory item idempotently.

    Args:
        session: Active async database session.
        alexandria_calling: Pooled Alexandria HTTP caller.
        row: Existing staged DagMemoryAdmissionORM row.
        request: Validated operator review action with optional edits.
    Return:
        Updated DagMemoryAdmissionReceiptSchema reflecting new status or idempotent replay.
    """
    action = MemoryDeferredDecisionActionEnum(request.action)
    current = row.deferred_status or MemoryDeferredResolutionStatusEnum.PENDING.value

    if current == MemoryDeferredResolutionStatusEnum.PROMOTED.value:
        if action == MemoryDeferredDecisionActionEnum.PROMOTE_TO_ALEXANDRIA:
            return _row_to_receipt(row=row, replayed=True)
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="MEMORY_DECISION_CONFLICT",
            message="Promoted settlement memory cannot be held or discarded",
            retryable=False,
        )
    if current == MemoryDeferredResolutionStatusEnum.DISCARDED.value:
        if action == MemoryDeferredDecisionActionEnum.DISCARD:
            return _row_to_receipt(row=row, replayed=True)
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="MEMORY_DECISION_CONFLICT",
            message="Discarded settlement memory cannot be promoted or held",
            retryable=False,
        )

    if action == MemoryDeferredDecisionActionEnum.PROMOTE_TO_ALEXANDRIA:
        candidate = StoredDagMemoryCandidateSchema.model_validate_json(row.candidate_json)
        provenance = MemoryProvenanceSchema.model_validate_json(row.provenance_json)
        final_title = request.title.strip() if request.title else candidate.title
        final_path = request.target_path.strip() if request.target_path else candidate.target_path
        final_tags = request.tags if request.tags is not None else candidate.tags
        final_body = request.markdown_body if request.markdown_body else candidate.markdown_body
        note_body = _build_alexandria_body(
            title=final_title,
            target_path=final_path,
            project=candidate.project,
            tags=final_tags,
            markdown_body=final_body,
            alexandria_type=candidate.alexandria_type,
            provenance=provenance,
        )
        receipt = await upsert_verified_alexandria_note(
            alexandria_calling=alexandria_calling,
            body=note_body,
        )
        row.alexandria_receipt_json = receipt.model_dump_json(by_alias=True)
        row.deferred_status = MemoryDeferredResolutionStatusEnum.PROMOTED.value
    elif action == MemoryDeferredDecisionActionEnum.HOLD:
        row.deferred_status = MemoryDeferredResolutionStatusEnum.DEFERRED_HOLD.value
    else:
        row.deferred_status = MemoryDeferredResolutionStatusEnum.DISCARDED.value
    row.updated_at_ms = now_epoch_ms()
    await session.flush()
    return _row_to_receipt(row=row, replayed=False)


class ConsoleDagMemoryAdmissionApplication:
    """List deferred DAG settlement memories and apply the operator decision on one."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        alexandria_calling: AlexandriaCalling,
    ) -> None:
        """Bind request-scoped DB session and Alexandria caller.

        Args:
            session: Request-scoped Console database session.
            alexandria_calling: Pooled Alexandria HTTP caller.
        Return:
            None.
        """
        self._session = session
        self._alexandria_calling = alexandria_calling

    async def list_pending_decisions(self) -> PendingMemoryAdmissionsResponse:
        """Return staged ADR-grade settlement memory items awaiting Decision Inbox review.

        Args:
            None.
        Return:
            PendingMemoryAdmissionsResponse ordered newest-updated first.
        """
        stmt = (
            select(DagMemoryAdmissionORM)
            .where(
                DagMemoryAdmissionORM.disposition
                == MemoryAdmissionDispositionEnum.DEFERRED_TO_DECISION_INBOX.value,
                DagMemoryAdmissionORM.deferred_status.in_(
                    (
                        MemoryDeferredResolutionStatusEnum.PENDING.value,
                        MemoryDeferredResolutionStatusEnum.DEFERRED_HOLD.value,
                    )
                ),
            )
            .order_by(DagMemoryAdmissionORM.updated_at_ms.desc())
            .limit(int(ConsoleMemoryBudgetEnum.MAX_PENDING_DECISIONS))
        )
        rows = (await self._session.scalars(stmt)).all()
        items = [_row_to_deferred_item(row=row) for row in rows]
        result = PendingMemoryAdmissionsResponse(items=items)
        return result

    async def decide_deferred_memory(
        self,
        *,
        decision_id: str,
        request: DecideDeferredMemoryRequest,
    ) -> DagMemoryAdmissionReceiptSchema:
        """Promote, hold, or discard one deferred settlement memory candidate in Decision Inbox.

        Args:
            decision_id: Target Decision Inbox UUID string.
            request: Validated operator decision action and optional edits.
        Return:
            Updated DagMemoryAdmissionReceiptSchema reflecting promotion or dismissal.
        """
        clean_id = decision_id.strip()
        if not clean_id or len(clean_id) > 128:
            raise console_bad_request_error("decisionId must be a non-empty bounded identifier")
        stmt = select(DagMemoryAdmissionORM).where(
            DagMemoryAdmissionORM.deferred_decision_id == clean_id
        )
        row = (await self._session.scalars(stmt)).first()
        if row is None:
            raise BaseExcept(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MEMORY_DECISION_NOT_FOUND",
                message=f"Deferred settlement memory decision '{decision_id}' was not found",
                retryable=False,
            )
        receipt = await _apply_deferred_decision(
            session=self._session,
            alexandria_calling=self._alexandria_calling,
            row=row,
            request=request,
        )
        await self._session.commit()
        result = receipt
        return result
