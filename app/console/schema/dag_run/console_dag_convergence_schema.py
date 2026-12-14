"""Strict schemas for G4 bounded convergence loops and #seq edge prompt provenance."""

import hashlib
from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    DagRunAcceptanceCriterionInputSchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunCircuitTrippedKind,
    DagRunReviewerVerdict,
    DagRunVerifierOutcome,
    NonNilCanonicalDagRunUUID,
    NonZeroDigestHex,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunReviewerVerdictEnum,
    DagRunVerifierOutcomeEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys, require_non_blank_str

_LOOP_SPEC_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (("requireReviewerGate", True),)
_ROUND_RECORD_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("reviewerVerdict", None),
    ("verifierOutcome", None),
    ("circuitTrippedKind", None),
    ("candidateTreeBlake3Hex", None),
    ("diffDigestHex", None),
    ("verifierSkipped", False),
    ("rejectionSummary", None),
)
_HANDOFF_PACKET_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("writeFiles", []),
    ("acceptanceCriteria", []),
    ("rejectionFeedback", []),
    ("contextPackIds", []),
)
_CONVERGENCE_RESPONSE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("convergenceLoop", None),
    ("rounds", []),
    ("promptReceipts", []),
)


def _validate_round_fast_fail_invariants(*, record: ConvergenceRoundRecordSchema) -> None:
    """Enforce Reviewer fast-fail consistency within one convergence round record.

    Args:
        record: Parsed ConvergenceRoundRecordSchema awaiting cross-field checks.
    Return:
        None.
    """
    verdict = record.reviewer_verdict
    outcome = record.verifier_outcome
    if verdict == DagRunReviewerVerdictEnum.REJECTED.value and outcome in (
        DagRunVerifierOutcomeEnum.PASSED.value,
        DagRunVerifierOutcomeEnum.FAILED.value,
    ):
        raise ValueError(
            "Reviewer REJECTED round triggers fast-fail and cannot record Verifier PASSED/FAILED"
        )
    if outcome == DagRunVerifierOutcomeEnum.SKIPPED_FAST_FAIL.value and not record.verifier_skipped:
        raise ValueError("verifierSkipped must be True when verifierOutcome is SKIPPED_FAST_FAIL")


def _validate_receipt_digest_matches_prompt(
    *,
    from_node_id: str,
    to_node_id: str,
    assembled_cli_prompt: str,
    dispatched_prompt_sha256: str,
) -> None:
    """Validate non-blank node IDs and exact SHA-256 digest provenance of dispatched prompt.

    Args:
        from_node_id: Upstream sender node identifier.
        to_node_id: Downstream recipient node identifier.
        assembled_cli_prompt: Full prompt text assembled and delivered to CLI runner.
        dispatched_prompt_sha256: Expected lowercase SHA-256 digest of ``assembled_cli_prompt``.
    Return:
        None.
    """
    require_non_blank_str(value=from_node_id, label="edgePromptReceipt.fromNodeId")
    require_non_blank_str(value=to_node_id, label="edgePromptReceipt.toNodeId")
    require_non_blank_str(value=assembled_cli_prompt, label="edgePromptReceipt.assembledCliPrompt")
    actual_sha256 = hashlib.sha256(assembled_cli_prompt.encode("utf-8")).hexdigest()
    if actual_sha256 != dispatched_prompt_sha256:
        raise ValueError(
            "edgePromptReceipt.dispatchedPromptSha256 does not match SHA-256 of assembledCliPrompt"
        )


def _validate_round_ordinals_monotone(*, rounds: list[ConvergenceRoundRecordSchema]) -> None:
    """Reject duplicate or out-of-order roundOrdinal entries in one convergence projection.

    Args:
        rounds: Ordered round records emitted for one DAG run.
    Return:
        None.
    """
    seen_rounds: set[int] = set()
    previous_round = 0
    for item in rounds:
        if item.round_ordinal in seen_rounds or item.round_ordinal <= previous_round:
            raise ValueError(
                f"convergence rounds must carry strictly increasing roundOrdinal values "
                f"(got {item.round_ordinal} after {previous_round})"
            )
        seen_rounds.add(item.round_ordinal)
        previous_round = item.round_ordinal


class ConvergenceLoopSpecSchema(StrictSchemaModel):
    """Bounded convergence loop configuration (`Worker <-> Reviewer -> Verifier`)."""

    max_rounds: Annotated[
        int,
        Field(
            alias="maxRounds",
            ge=1,
            le=12,
            description="Maximum bounded review-rework rounds before EscalatedToDecisionInbox.",
        ),
    ]
    require_reviewer_gate: Annotated[
        bool,
        Field(
            alias="requireReviewerGate",
            description="When True, Reviewer rejection fast-fails before Verifier execution.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply default ``requireReviewerGate=True`` when omitted.

        Args:
            value: Unvalidated ConvergenceLoopSpec JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_LOOP_SPEC_OPTIONAL_KEYS)
        return result


class ConvergenceRoundRecordSchema(StrictSchemaModel):
    """Per-round execution, fast-fail verdict, and circuit-breaker state for a convergence loop."""

    round_ordinal: Annotated[
        int,
        Field(alias="roundOrdinal", ge=1, le=64, description="1-based convergence round index."),
    ]
    worker_attempt: Annotated[
        int,
        Field(alias="workerAttempt", ge=1, le=64, description="1-based worker attempt ordinal."),
    ]
    reviewer_verdict: Annotated[
        DagRunReviewerVerdict | None,
        Field(
            alias="reviewerVerdict",
            description="Reviewer fast-fail gate verdict (PENDING/APPROVED/REJECTED/SKIPPED).",
        ),
    ]
    verifier_outcome: Annotated[
        DagRunVerifierOutcome | None,
        Field(
            alias="verifierOutcome",
            description="Verifier mechanical check outcome (including SKIPPED_FAST_FAIL).",
        ),
    ]
    circuit_tripped_kind: Annotated[
        DagRunCircuitTrippedKind | None,
        Field(
            alias="circuitTrippedKind",
            description="Optional circuit breaker trip classification when loop halted early.",
        ),
    ]
    candidate_tree_blake3_hex: Annotated[
        str | None,
        Field(
            alias="candidateTreeBlake3Hex",
            max_length=128,
            description="Optional candidate workspace tree BLAKE3 digest reviewed in this round.",
        ),
    ]
    diff_digest_hex: Annotated[
        str | None,
        Field(
            alias="diffDigestHex",
            max_length=128,
            description="Optional diff SHA-256 digest reviewed in this round.",
        ),
    ]
    verifier_skipped: Annotated[
        bool,
        Field(
            alias="verifierSkipped",
            description="True when Reviewer fast-fail skipped heavy Verifier execution.",
        ),
    ]
    rejection_summary: Annotated[
        str | None,
        Field(
            alias="rejectionSummary",
            max_length=4_000,
            description="Optional structured rejection reason fed back to next round Worker.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted nullable/default convergence round fields cleanly.

        Args:
            value: Unvalidated round record JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_ROUND_RECORD_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_fast_fail_consistency(self) -> Self:
        """Ensure Reviewer rejection and Verifier skip flags do not contradict.

        Args:
            None.
        Return:
            Validated ConvergenceRoundRecordSchema instance.
        """
        _validate_round_fast_fail_invariants(record=self)
        result = self
        return result


class StructuredHandoffPacketSchema(StrictSchemaModel):
    """Typed handoff envelope transmitted across an edge prior to prompt assembly."""

    write_files: Annotated[
        list[str],
        Field(
            alias="writeFiles",
            max_length=256,
            description="Write-scoped workspace paths bound to this dispatch.",
        ),
    ]
    acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionInputSchema | str],
        Field(
            alias="acceptanceCriteria",
            max_length=32,
            description="Acceptance criteria forwarded to the target node.",
        ),
    ]
    rejection_feedback: Annotated[
        list[str],
        Field(
            alias="rejectionFeedback",
            max_length=64,
            description="Prior round Reviewer/Verifier defect notes injected on rework.",
        ),
    ]
    context_pack_ids: Annotated[
        list[str],
        Field(
            alias="contextPackIds",
            max_length=64,
            description="Context pack identifiers injected at turn start.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_lists(cls, value: JsonValue) -> JsonValue:
        """Supply empty lists when optional structured handoff packet keys are omitted.

        Args:
            value: Unvalidated handoff packet JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_HANDOFF_PACKET_OPTIONAL_KEYS)
        return result


class EdgeDispatchedPromptReceiptSchema(StrictSchemaModel):
    """Immutable #seq prompt lineage receipt captured for one dispatched DAG edge transition."""

    event_seq: Annotated[
        int,
        Field(alias="eventSeq", ge=1, description="Monotonic DAG-run event sequence (#seq)."),
    ]
    from_node_id: Annotated[
        str,
        Field(
            alias="fromNodeId",
            min_length=1,
            max_length=128,
            description="Upstream sender node identifier.",
        ),
    ]
    to_node_id: Annotated[
        str,
        Field(
            alias="toNodeId",
            min_length=1,
            max_length=128,
            description="Downstream recipient node identifier.",
        ),
    ]
    sender_turn_summary: Annotated[
        str,
        Field(
            alias="senderTurnSummary",
            max_length=32_768,
            description="Raw summary recorded by the sender node.",
        ),
    ]
    structured_handoff_packet: Annotated[
        StructuredHandoffPacketSchema,
        Field(
            alias="structuredHandoffPacket",
            description="Structured handoff metadata compiled for this edge.",
        ),
    ]
    assembled_cli_prompt: Annotated[
        str,
        Field(
            alias="assembledCliPrompt",
            min_length=1,
            max_length=262_144,
            description="Exact final prompt text assembled and dispatched to the CLI runner.",
        ),
    ]
    dispatched_prompt_sha256: Annotated[
        NonZeroDigestHex,
        Field(
            alias="dispatchedPromptSha256",
            description="Exact SHA-256 hex digest of ``assembledCliPrompt``.",
        ),
    ]
    round_ordinal: Annotated[
        int,
        Field(alias="roundOrdinal", ge=1, le=64, description="1-based convergence round ordinal."),
    ]
    attempt_ordinal: Annotated[
        int,
        Field(
            alias="attemptOrdinal",
            ge=1,
            le=64,
            description="1-based dispatch attempt ordinal for diffing v1/v2/v3 prompts.",
        ),
    ]

    @model_validator(mode="after")
    def validate_prompt_provenance(self) -> Self:
        """Enforce non-blank node labels and exact SHA-256 match against assembled prompt text.

        Args:
            None.
        Return:
            Validated EdgeDispatchedPromptReceiptSchema instance.
        """
        _validate_receipt_digest_matches_prompt(
            from_node_id=self.from_node_id,
            to_node_id=self.to_node_id,
            assembled_cli_prompt=self.assembled_cli_prompt,
            dispatched_prompt_sha256=self.dispatched_prompt_sha256,
        )
        result = self
        return result


class ConsoleDagRunConvergenceResponse(StrictSchemaModel):
    """Projected bounded convergence loop state, round records, and #seq prompt receipts."""

    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="workspaceId", description="Target Workspace UUID."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="dagRunId", description="Target DAG-run UUID."),
    ]
    convergence_loop: Annotated[
        ConvergenceLoopSpecSchema | None,
        Field(
            alias="convergenceLoop",
            description="Configured bounded convergence loop spec when present.",
        ),
    ]
    rounds: Annotated[
        list[ConvergenceRoundRecordSchema],
        Field(
            max_length=64,
            description="Ordered per-round Worker/Reviewer/Verifier records.",
        ),
    ]
    prompt_receipts: Annotated[
        list[EdgeDispatchedPromptReceiptSchema],
        Field(
            alias="promptReceipts",
            max_length=256,
            description="Ordered #seq edge prompt lineage receipts.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults when optional convergence projection arrays are omitted.

        Args:
            value: Unvalidated Orchestration convergence projection payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONVERGENCE_RESPONSE_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_monotone_rounds(self) -> Self:
        """Ensure round records carry strictly increasing roundOrdinal values.

        Args:
            None.
        Return:
            Validated ConsoleDagRunConvergenceResponse instance.
        """
        _validate_round_ordinals_monotone(rounds=self.rounds)
        result = self
        return result
