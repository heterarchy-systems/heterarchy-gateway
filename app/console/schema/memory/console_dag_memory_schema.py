"""Strict schemas for G5 DAG settlement memory admissions and Decision Inbox promotion."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.console.schema.discussion.console_discussion_schema import DiscussionAdrReceiptSchema
from app.console.schema.types.console_memory_types import (
    WireAlexandriaNoteType,
    WireMemoryAdmissionDisposition,
    WireMemoryDeferredDecisionAction,
    WireMemoryDeferredResolutionStatus,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunCommitOid,
    NonNilCanonicalDagRunUUID,
    NonZeroDigestHex,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_memory_enums import ConsoleMemoryBudgetEnum
from app.shared.types.wire_scalar_types import (
    fill_optional_wire_keys,
    reject_control_chars,
    require_non_blank_str,
)

_CANDIDATE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("project", None),
    ("tags", []),
    ("alexandriaType", "implementation_history"),
)
_RECEIPT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("alexandriaReceipt", None),
    ("deferredDecisionId", None),
    ("deferredStatus", None),
)
_DECIDE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("targetPath", None),
    ("tags", None),
    ("markdownBody", None),
)


def _validate_vault_relative_path(*, raw_path: str, label: str) -> None:
    """Reject blank, control-character, backslash, or absolute Vault target paths.

    Args:
        raw_path: Candidate Vault-relative Markdown path.
        label: Field label included in validation errors.
    """
    require_non_blank_str(value=raw_path, label=label)
    reject_control_chars(value=raw_path, allow_newlines=False, label=label)
    if raw_path.strip().startswith("/") or "\\" in raw_path:
        raise ValueError(f"{label} must be a clean Vault-relative POSIX path")


def _validate_candidate_inputs(*, candidate: StoredDagMemoryCandidateSchema) -> None:
    """Reject blank fields, control characters, or malformed target paths on one candidate.

    Args:
        candidate: Parsed candidate awaiting semantic validation.
    """
    require_non_blank_str(value=candidate.title, label="candidate.title")
    require_non_blank_str(value=candidate.markdown_body, label="candidate.markdownBody")
    require_non_blank_str(value=candidate.rationale, label="candidate.rationale")
    _validate_vault_relative_path(raw_path=candidate.target_path, label="candidate.targetPath")


def _validate_optional_vault_path(*, target_path: str | None) -> None:
    """Validate optional override targetPath for control characters and relative POSIX form.

    Args:
        target_path: Optional operator-supplied Vault-relative path override.
    """
    if target_path is None:
        return
    _validate_vault_relative_path(raw_path=target_path, label="decision.targetPath")


def _validate_unique_candidate_slugs(*, candidates: list[DagMemoryCandidateInputSchema]) -> None:
    """Reject duplicate candidateSlug entries inside one settlement admission batch.

    Args:
        candidates: Candidate list supplied for a single DAG run settlement.
    """
    seen: set[str] = set()
    for item in candidates:
        if item.candidate_slug in seen:
            raise ValueError(f"Duplicate candidateSlug '{item.candidate_slug}' in batch")
        seen.add(item.candidate_slug)


class MemoryProvenanceSchema(StrictSchemaModel):
    """Immutable run, commit, #seq range, and verification receipt provenance."""

    dag_run_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="dagRunId", description="Settled DAG-run UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="workspaceId", description="Target Workspace UUID."),
    ]
    converged_commit_oid: Annotated[
        DagRunCommitOid,
        Field(alias="convergedCommitOid", description="Converged Forge Git commit OID."),
    ]
    event_seq_start: Annotated[
        int,
        Field(alias="eventSeqStart", ge=1, description="Inclusive start #seq event ordinal."),
    ]
    event_seq_end: Annotated[
        int,
        Field(alias="eventSeqEnd", ge=1, description="Inclusive end #seq event ordinal."),
    ]
    verification_receipt_sha256: Annotated[
        NonZeroDigestHex,
        Field(
            alias="verificationReceiptSha256",
            description="Nonzero lowercase SHA-256 digest proving Verifier gate passage.",
        ),
    ]

    @model_validator(mode="after")
    def validate_seq_range(self) -> Self:
        """Ensure eventSeqEnd is greater than or equal to eventSeqStart.

        Args:
            None.
        Return:
            Validated MemoryProvenanceSchema instance.
        """
        if self.event_seq_end < self.event_seq_start:
            raise ValueError("provenance.eventSeqEnd must be >= eventSeqStart")
        result = self
        return result


class StoredDagMemoryCandidateSchema(StrictSchemaModel):
    """One staged candidate; rows stored before the note type was narrowed hold any string."""

    candidate_slug: Annotated[
        str,
        Field(
            alias="candidateSlug",
            pattern=r"^[a-z0-9][a-z0-9-]{0,63}$",
            description="Stable slug used to derive idempotency_key ``dag-memory:<dag_run_id>:<slug>``.",
        ),
    ]
    title: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(ConsoleMemoryBudgetEnum.MAX_TITLE_CHARS),
            description="Note title stored or staged.",
        ),
    ]
    target_path: Annotated[
        str,
        Field(
            alias="targetPath",
            min_length=1,
            max_length=int(ConsoleMemoryBudgetEnum.MAX_PATH_CHARS),
            description="Vault-relative Markdown note path.",
        ),
    ]
    project: Annotated[
        str | None,
        Field(max_length=200, description="Optional Alexandria project slug."),
    ]
    tags: Annotated[
        list[str],
        Field(max_length=int(ConsoleMemoryBudgetEnum.MAX_TAGS), description="Candidate note tags."),
    ]
    markdown_body: Annotated[
        str,
        Field(
            alias="markdownBody",
            min_length=1,
            max_length=int(ConsoleMemoryBudgetEnum.MAX_BODY_CHARS),
            description="Proposed Markdown content.",
        ),
    ]
    disposition: Annotated[
        WireMemoryAdmissionDisposition,
        Field(
            description="Three-tier judgment: ADMITTED_AUTO, DEFERRED_TO_DECISION_INBOX, or REJECTED_EPHEMERAL."
        ),
    ]
    rationale: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(ConsoleMemoryBudgetEnum.MAX_RATIONALE_CHARS),
            description="Explicit admission, deferral, or ephemeral rejection rationale.",
        ),
    ]
    alexandria_type: Annotated[
        str,
        Field(
            alias="alexandriaType",
            description="Alexandria note type for auto-admitted or promoted notes.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional candidate fields.

        Args:
            value: Unvalidated memory candidate JSON object.
        Return:
            Normalized candidate payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CANDIDATE_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_candidate(self) -> Self:
        """Enforce non-blank strings and relative vault path safety.

        Args:
            None.
        Return:
            Validated candidate instance.
        """
        _validate_candidate_inputs(candidate=self)
        result = self
        return result


class DagMemoryCandidateInputSchema(StoredDagMemoryCandidateSchema):
    """One settlement memory extraction candidate tagged with three-tier admission disposition."""

    alexandria_type: Annotated[
        WireAlexandriaNoteType,
        Field(
            alias="alexandriaType",
            description="Alexandria note type for auto-admitted or promoted notes.",
        ),
    ]


class AdmitDagSettlementMemoryRequest(StrictSchemaModel):
    """Batch request admitting, staging, or auditing Synthesizer memory candidates."""

    provenance: Annotated[
        MemoryProvenanceSchema,
        Field(description="Settled DAG run, commit OID, #seq window, and verification proof."),
    ]
    candidates: Annotated[
        list[DagMemoryCandidateInputSchema],
        Field(
            min_length=1,
            max_length=int(ConsoleMemoryBudgetEnum.MAX_CANDIDATES_PER_SETTLEMENT),
            description="Ordered memory admission candidates emitted at DAG settlement.",
        ),
    ]

    @model_validator(mode="after")
    def validate_unique_slugs(self) -> Self:
        """Reject duplicate candidateSlug items inside a single settlement request.

        Args:
            None.
        Return:
            Validated AdmitDagSettlementMemoryRequest instance.
        """
        _validate_unique_candidate_slugs(candidates=self.candidates)
        result = self
        return result


class DagMemoryAdmissionReceiptSchema(StrictSchemaModel):
    """Auditable admission, inbox staging, or ephemeral rejection receipt."""

    candidate_slug: Annotated[str, Field(alias="candidateSlug", description="Candidate slug.")]
    disposition: Annotated[
        WireMemoryAdmissionDisposition,
        Field(description="Recorded three-tier admission disposition."),
    ]
    idempotency_key: Annotated[
        str,
        Field(
            alias="idempotencyKey",
            description="Deterministic Alexandria key ``dag-memory:<dag_run_id>:<slug>``.",
        ),
    ]
    rationale: Annotated[str, Field(description="Audit rationale recorded for this disposition.")]
    provenance: Annotated[
        MemoryProvenanceSchema,
        Field(description="Exact run/commit/#seq provenance bound to this receipt."),
    ]
    event_seq_range: Annotated[
        str,
        Field(
            alias="eventSeqRange",
            description="Human-readable inclusive #seq span ``<start>..<end>``.",
        ),
    ]
    alexandria_receipt: Annotated[
        DiscussionAdrReceiptSchema | None,
        Field(
            alias="alexandriaReceipt",
            description="Verified Alexandria upsert receipt when auto-admitted or promoted.",
        ),
    ]
    deferred_decision_id: Annotated[
        str | None,
        Field(
            alias="deferredDecisionId",
            description="Decision Inbox identifier when disposition is DEFERRED_TO_DECISION_INBOX.",
        ),
    ]
    deferred_status: Annotated[
        WireMemoryDeferredResolutionStatus | None,
        Field(
            alias="deferredStatus",
            description="Decision Inbox review state when deferred.",
        ),
    ]
    replayed: Annotated[
        bool,
        Field(description="True when served idempotently from an earlier matching admission."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply None for omitted optional receipt fields.

        Args:
            value: Unvalidated admission receipt JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_RECEIPT_OPTIONAL_KEYS)
        return result


class AdmitDagSettlementMemoryResponse(StrictSchemaModel):
    """Structured admission receipt list returned after DAG settlement memory processing."""

    dag_run_id: Annotated[NonNilCanonicalDagRunUUID, Field(alias="dagRunId")]
    workspace_id: Annotated[NonNilCanonicalDagRunUUID, Field(alias="workspaceId")]
    receipts: Annotated[
        list[DagMemoryAdmissionReceiptSchema],
        Field(description="Per-candidate audit and Alexandria upsert receipts."),
    ]


class DeferredMemoryDecisionItem(StrictSchemaModel):
    """Decision Inbox card representing one ADR-grade DAG settlement memory awaiting review."""

    decision_id: Annotated[str, Field(alias="decisionId")]
    dag_run_id: Annotated[NonNilCanonicalDagRunUUID, Field(alias="dagRunId")]
    workspace_id: Annotated[NonNilCanonicalDagRunUUID, Field(alias="workspaceId")]
    candidate_slug: Annotated[str, Field(alias="candidateSlug")]
    title: Annotated[str, Field(description="Candidate note title.")]
    target_path: Annotated[str, Field(alias="targetPath", description="Vault-relative note path.")]
    tags: Annotated[list[str], Field(description="Candidate tags.")]
    markdown_body: Annotated[str, Field(alias="markdownBody", description="Proposed note body.")]
    rationale: Annotated[str, Field(description="Why Synthesizer flagged this as ADR-grade.")]
    idempotency_key: Annotated[str, Field(alias="idempotencyKey")]
    provenance: Annotated[MemoryProvenanceSchema, Field(description="Run/commit/#seq provenance.")]
    event_seq_range: Annotated[str, Field(alias="eventSeqRange")]
    status: Annotated[
        WireMemoryDeferredResolutionStatus, Field(description="PENDING or DEFERRED_HOLD.")
    ]
    created_at_ms: Annotated[int, Field(alias="createdAtMs", ge=0)]
    updated_at_ms: Annotated[int, Field(alias="updatedAtMs", ge=0)]


class PendingMemoryAdmissionsResponse(StrictSchemaModel):
    """Bounded list of staged DAG settlement memories awaiting operator decision."""

    items: Annotated[
        list[DeferredMemoryDecisionItem],
        Field(description="Pending/held ADR-grade settlement memory decisions."),
    ]


class DecideDeferredMemoryRequest(StrictSchemaModel):
    """1-click operator decision promoting, holding, or discarding a staged settlement memory."""

    action: Annotated[
        WireMemoryDeferredDecisionAction,
        Field(description="Operator action: promote_to_alexandria, hold, or discard."),
    ]
    title: Annotated[
        str | None,
        Field(max_length=int(ConsoleMemoryBudgetEnum.MAX_TITLE_CHARS)),
    ]
    target_path: Annotated[
        str | None,
        Field(alias="targetPath", max_length=int(ConsoleMemoryBudgetEnum.MAX_PATH_CHARS)),
    ]
    tags: Annotated[
        list[str] | None,
        Field(max_length=int(ConsoleMemoryBudgetEnum.MAX_TAGS)),
    ]
    markdown_body: Annotated[
        str | None,
        Field(alias="markdownBody", max_length=int(ConsoleMemoryBudgetEnum.MAX_BODY_CHARS)),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted optional operator review overrides with None.

        Args:
            value: Unvalidated memory decision JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_DECIDE_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_optional_review_overrides(self) -> Self:
        """Ensure optional title, targetPath, and markdownBody overrides stay clean when supplied.

        Args:
            None.
        Return:
            Validated DecideDeferredMemoryRequest instance.
        """
        if self.title is not None:
            require_non_blank_str(value=self.title, label="decision.title")
        if self.markdown_body is not None:
            require_non_blank_str(value=self.markdown_body, label="decision.markdownBody")
        _validate_optional_vault_path(target_path=self.target_path)
        result = self
        return result
