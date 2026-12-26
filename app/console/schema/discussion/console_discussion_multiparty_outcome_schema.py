"""Multiparty Discussion budget, phase plan, resolution, receipts, and attribution schemas."""

from typing import Annotated

from pydantic import Field

from app.console.schema.types.console_discussion_types import (
    WireDiscussionAssistantRunStatus,
    WireDiscussionEvidenceRelation,
    WireDiscussionEvidenceStatus,
    WireDiscussionIssueCategory,
    WireDiscussionIssueConsensusGrade,
    WireDiscussionIssueStatus,
    WireDiscussionMechanicalEvidenceStatus,
    WireDiscussionPhaseKind,
    WireDiscussionQuestionStatus,
    WireDiscussionSeatProvider,
    WireDiscussionStanceKind,
)
from app.shared.base_schema import StrictSchemaModel


class DiscussionBudgetStateSchema(StrictSchemaModel):
    """Two-pool call budget tracker protecting Phase 3.5 draft and Phase 4/5 closing reserve."""

    debater_count: Annotated[int, Field(alias="debaterCount", description="Debater count N.", ge=2)]
    total_call_limit: Annotated[
        int, Field(alias="totalCallLimit", description="Total configured model call budget.", ge=1)
    ]
    closing_reserve_calls: Annotated[
        int, Field(alias="closingReserveCalls", description="Locked Phase 4+5 reserve (N+1).", ge=1)
    ]
    draft_reserve_calls: Annotated[
        int,
        Field(alias="draftReserveCalls", description="Protected Phase 3.5 draft reserve.", ge=0),
    ]
    general_pool_limit: Annotated[
        int, Field(alias="generalPoolLimit", description="General execution pool capacity.", ge=0)
    ]
    general_calls_used: Annotated[
        int, Field(alias="generalCallsUsed", description="General pool calls consumed.", ge=0)
    ]
    closing_calls_used: Annotated[
        int, Field(alias="closingCallsUsed", description="Closing reserve calls consumed.", ge=0)
    ]
    assistant_calls_used: Annotated[
        int,
        Field(alias="assistantCallsUsed", description="Backstage assistant calls consumed.", ge=0),
    ]
    retry_calls_used: Annotated[
        int, Field(alias="retryCallsUsed", description="Retry calls consumed.", ge=0)
    ]
    format_repair_calls_used: Annotated[
        int, Field(alias="formatRepairCallsUsed", description="Format repair calls consumed.", ge=0)
    ]
    extra_review_cycles_used: Annotated[
        int,
        Field(alias="extraReviewCyclesUsed", description="Extra cross-review cycles used.", ge=0),
    ]
    max_extra_review_cycles: Annotated[
        int,
        Field(alias="maxExtraReviewCycles", description="Maximum extra cross-review cycles.", ge=0),
    ]
    draft_published: Annotated[
        bool, Field(alias="draftPublished", description="True once Phase 3.5 draft is published.")
    ]
    budget_exhausted_waiting: Annotated[
        bool,
        Field(alias="budgetExhaustedWaiting", description="True when awaiting user budget top-up."),
    ]
    required_extra_calls_min: Annotated[
        int | None,
        Field(
            alias="requiredExtraCallsMin", description="Minimum additional calls needed if waiting."
        ),
    ]
    required_extra_calls_max: Annotated[
        int | None,
        Field(
            alias="requiredExtraCallsMax", description="Maximum additional calls needed if waiting."
        ),
    ]
    waiting_phase_id: Annotated[
        str | None,
        Field(
            alias="waitingPhaseId",
            description="Optional round (rebuttal or extra re-ask) the budget top-up wait is for.",
        ),
    ]
    top_up_declined_phases: Annotated[
        list[str],
        Field(
            alias="topUpDeclinedPhases",
            description="Optional rounds the user already declined to fund (empty when none).",
        ),
    ]


class DiscussionIssueSchema(StrictSchemaModel):
    """Structured deliberation issue tracked across Phases 2..5."""

    issue_id: Annotated[str, Field(alias="issueId", description="Unique issue identifier.")]
    title: Annotated[str, Field(description="Concise issue title.")]
    category: Annotated[WireDiscussionIssueCategory, Field(description="Issue taxonomy category.")]
    description: Annotated[str, Field(description="Detailed issue description.")]
    status: Annotated[WireDiscussionIssueStatus, Field(description="Issue lifecycle status.")]
    priority: Annotated[int, Field(description="Display priority rank.", ge=0)]
    source_turn_seqs: Annotated[
        list[int], Field(alias="sourceTurnSeqs", description="Originating turn sequence numbers.")
    ]
    deferred_reason: Annotated[
        str | None, Field(alias="deferredReason", description="Optional reason when deferred.")
    ]
    current_draft_revision: Annotated[
        int | None,
        Field(alias="currentDraftRevision", description="Latest Phase 3.5 draft revision number."),
    ]


class DiscussionPhasePlanAssignmentSchema(StrictSchemaModel):
    """Targeted cross-review assignment within a Moderator PhasePlan."""

    issue_id: Annotated[str, Field(alias="issueId", description="Target issue identifier.")]
    source_claim_id: Annotated[
        str | None, Field(alias="sourceClaimId", description="Optional source claim identifier.")
    ]
    source_turn_seq: Annotated[
        int | None, Field(alias="sourceTurnSeq", description="Originating turn sequence.")
    ]
    participant_id: Annotated[
        str, Field(alias="participantId", description="Assigned debater participant id.")
    ]
    required: Annotated[bool, Field(description="True when response is mandatory.")]
    question: Annotated[str, Field(description="Targeted cross-review question.")]
    parallelizable: Annotated[bool, Field(description="True when runnable in parallel.")]
    max_response_chars: Annotated[
        int | None, Field(alias="maxResponseChars", description="Optional response length cap.")
    ]
    asked_by_participant_id: Annotated[
        str | None,
        Field(
            alias="askedByParticipantId",
            description="Who asked: moderator id, or a debater seat id for rebuttal rounds.",
        ),
    ]


class DiscussionPhasePlanSchema(StrictSchemaModel):
    """Validated Phase 3 cross-review plan proposed by the Moderator."""

    plan_id: Annotated[str, Field(alias="planId", description="Unique plan identifier.")]
    phase_id: Annotated[str, Field(alias="phaseId", description="Phase identifier.")]
    cycle_index: Annotated[
        int, Field(alias="cycleIndex", description="Cross-review cycle index.", ge=0)
    ]
    baseline_id: Annotated[str, Field(alias="baselineId", description="Input baseline identifier.")]
    issues: Annotated[list[DiscussionIssueSchema], Field(description="Active issues in plan.")]
    assignments: Annotated[
        list[DiscussionPhasePlanAssignmentSchema],
        Field(description="Validated participant assignments."),
    ]
    deferred_issues: Annotated[
        list[DiscussionIssueSchema],
        Field(alias="deferredIssues", description="Issues explicitly deferred to backlog."),
    ]


class DiscussionResolutionDraftSchema(StrictSchemaModel):
    """Phase 3.5 provisional resolution draft reviewed in Phase 4."""

    issue_id: Annotated[str, Field(alias="issueId", description="Target issue identifier.")]
    revision: Annotated[int, Field(description="1-based draft revision number.", ge=1)]
    statement: Annotated[str, Field(description="Provisional resolution statement.")]
    conditions: Annotated[list[str], Field(description="Applicability conditions.")]
    cited_turns: Annotated[
        list[int], Field(alias="citedTurns", description="Cited source turn seqs.")
    ]
    unresolved_points: Annotated[
        list[str], Field(alias="unresolvedPoints", description="Explicit unresolved points.")
    ]
    published_turn_seq: Annotated[
        int,
        Field(alias="publishedTurnSeq", description="Moderator turn seq that issued draft.", ge=0),
    ]
    published_at_ms: Annotated[
        int, Field(alias="publishedAtMs", description="Publication epoch ms.", ge=0)
    ]


class DiscussionFinalStanceSchema(StrictSchemaModel):
    """Explicit participant stance on a Phase 3.5 ResolutionDraft (issueId, draftRevision)."""

    participant_id: Annotated[
        str, Field(alias="participantId", description="Submitting debater participant id.")
    ]
    issue_id: Annotated[str, Field(alias="issueId", description="Target issue identifier.")]
    draft_revision: Annotated[
        int, Field(alias="draftRevision", description="Reviewed draft revision number.", ge=1)
    ]
    stance: Annotated[WireDiscussionStanceKind, Field(description="Explicit stance value.")]
    condition_or_reason: Annotated[
        str | None,
        Field(
            alias="conditionOrReason", description="Required premise, counter-evidence, or reason."
        ),
    ]
    changed_from_opening: Annotated[
        str | None,
        Field(alias="changedFromOpening", description="Summary of changes since Phase 1 opening."),
    ]
    turn_seq: Annotated[
        int | None, Field(alias="turnSeq", description="Persisted turn seq when submitted.")
    ]


class DiscussionParticipantFailureSchema(StrictSchemaModel):
    """Per-seat execution or quota failure preserved across concurrent parallel failures."""

    participant_id: Annotated[
        str, Field(alias="participantId", description="Failed participant id.")
    ]
    step_id: Annotated[str, Field(alias="stepId", description="Failed step identity.")]
    phase_id: Annotated[
        str | None, Field(alias="phaseId", description="Optional phase identifier.")
    ]
    required: Annotated[bool, Field(description="True when the failed response was mandatory.")]
    reason_code: Annotated[str, Field(alias="reasonCode", description="Machine failure code.")]
    message: Annotated[str, Field(description="Human-readable diagnostic message.")]
    retryable: Annotated[bool, Field(description="True when safe retry is possible.")]
    quota_exhausted: Annotated[
        bool, Field(alias="quotaExhausted", description="True when provider quota was exhausted.")
    ]
    failed_at_ms: Annotated[int, Field(alias="failedAtMs", description="Failure epoch ms.", ge=0)]


class DiscussionIssueOutcomeSchema(StrictSchemaModel):
    """Machine-verified conclusion and consensus grade for one issue."""

    issue_id: Annotated[str, Field(alias="issueId", description="Issue identifier.")]
    draft_revision: Annotated[
        int, Field(alias="draftRevision", description="Reviewed draft revision number.", ge=1)
    ]
    grade: Annotated[
        WireDiscussionIssueConsensusGrade,
        Field(description="Authoritative Backend consensus grade."),
    ]
    modified_from_draft: Annotated[
        bool,
        Field(
            alias="modifiedFromDraft",
            description="True if Phase 5 altered the Phase 3.5 draft statement/conditions.",
        ),
    ]
    summary: Annotated[str, Field(description="Issue conclusion summary.")]
    stances: Annotated[
        list[DiscussionFinalStanceSchema], Field(description="Per-participant explicit stances.")
    ]
    evidence_status: Annotated[
        WireDiscussionEvidenceStatus,
        Field(alias="evidenceStatus", description="Issue evidence status."),
    ]


class DiscussionParticipationMissingSchema(StrictSchemaModel):
    """Missing required participation record."""

    participant_id: Annotated[
        str, Field(alias="participantId", description="Missing participant id.")
    ]
    phase_id: Annotated[str, Field(alias="phaseId", description="Phase where response was missed.")]
    reason: Annotated[str, Field(description="Reason for missing participation.")]


class DiscussionParticipationCompletenessSchema(StrictSchemaModel):
    """Participation completeness axis."""

    complete: Annotated[bool, Field(description="True iff all required responses were received.")]
    required_total: Annotated[
        int, Field(alias="requiredTotal", description="Total required responses.", ge=0)
    ]
    required_completed: Annotated[
        int, Field(alias="requiredCompleted", description="Completed required responses.", ge=0)
    ]
    missing: Annotated[
        list[DiscussionParticipationMissingSchema],
        Field(description="Explicit list of missing participant responses."),
    ]


class DiscussionAssistantReceiptSchema(StrictSchemaModel):
    """Redacted per-seat backstage assistant lifecycle receipt (private reports strictly forbidden)."""

    receipt_id: Annotated[
        str,
        Field(alias="receiptId", description="Stable backstage assistant receipt identifier."),
    ]
    participant_id: Annotated[
        str,
        Field(alias="participantId", description="Owning debater participant identifier."),
    ]
    phase_id: Annotated[
        str,
        Field(alias="phaseId", description="Deliberation phase identifier."),
    ]
    step_id: Annotated[
        str,
        Field(alias="stepId", description="Owning debater step identifier."),
    ]
    assistant_index: Annotated[
        int,
        Field(
            alias="assistantIndex", description="1-based assistant slot index (1..=3).", ge=1, le=3
        ),
    ]
    assistant_total: Annotated[
        int,
        Field(
            alias="assistantTotal",
            description="Total configured assistant slots for this seat (1..=3).",
            ge=1,
            le=3,
        ),
    ]
    provider: Annotated[
        WireDiscussionSeatProvider,
        Field(description="Target CLI provider for this assistant slot."),
    ]
    model_id: Annotated[
        str,
        Field(alias="modelId", description="CLI model identifier for this assistant slot."),
    ]
    status: Annotated[
        WireDiscussionAssistantRunStatus,
        Field(description="Redacted assistant execution lifecycle status."),
    ]
    reason_code: Annotated[
        str | None,
        Field(alias="reasonCode", description="Optional machine reason code for skip/fail/cancel."),
    ]
    input_sha256: Annotated[
        str,
        Field(alias="inputSha256", description="SHA-256 digest of the assistant input snapshot."),
    ]
    budget_settled: Annotated[
        bool,
        Field(alias="budgetSettled", description="True once budget reservation has been settled."),
    ]
    latency_ms: Annotated[
        int | None,
        Field(alias="latencyMs", description="Optional assistant execution latency in ms.", ge=0),
    ]
    updated_at_ms: Annotated[
        int,
        Field(alias="updatedAtMs", description="Last receipt update time in Unix ms.", ge=0),
    ]


class DiscussionUnresolvedQuestionSchema(StrictSchemaModel):
    """Tracked cross-review question remaining partial or unanswered in outcome axes."""

    question_id: Annotated[
        str,
        Field(alias="questionId", description="Stable tracked question identifier."),
    ]
    issue_id: Annotated[
        str,
        Field(alias="issueId", description="Target deliberation issue identifier."),
    ]
    participant_id: Annotated[
        str,
        Field(alias="participantId", description="Participant assigned to answer the question."),
    ]
    question: Annotated[
        str,
        Field(description="Tracked cross-review question text."),
    ]
    status: Annotated[
        WireDiscussionQuestionStatus,
        Field(description="Question resolution status (answered/partial/unanswered)."),
    ]
    reask_count: Annotated[
        int,
        Field(
            alias="reaskCount",
            description="Number of bounded re-ask cycles executed for this question.",
            ge=0,
        ),
    ]
    reason_code: Annotated[
        str | None,
        Field(alias="reasonCode", description="Optional machine reason code for unresolved state."),
    ]


class DiscussionEvidenceReceiptSchema(StrictSchemaModel):
    """Server-verified mechanical evidence receipt separated from model claim-relation judgment."""

    source_id: Annotated[
        str,
        Field(alias="sourceId", description="Stable evidence source receipt identifier."),
    ]
    issue_id: Annotated[
        str | None,
        Field(alias="issueId", description="Optional associated deliberation issue identifier."),
    ]
    claim_id: Annotated[
        str | None,
        Field(alias="claimId", description="Optional associated claim identifier."),
    ]
    locator: Annotated[
        str,
        Field(description="Workspace path, URL, or citation locator checked by the server."),
    ]
    mechanical_status: Annotated[
        WireDiscussionMechanicalEvidenceStatus,
        Field(
            alias="mechanicalStatus",
            description="Server-verified mechanical evidence verification status.",
        ),
    ]
    content_sha256: Annotated[
        str | None,
        Field(
            alias="contentSha256",
            description="Optional SHA-256 digest of mechanically verified local content.",
        ),
    ]
    model_relation: Annotated[
        WireDiscussionEvidenceRelation | None,
        Field(
            alias="modelRelation",
            description="Optional model-assessed claim relation (distinct from mechanical proof).",
        ),
    ]
    evaluated_by: Annotated[
        str | None,
        Field(alias="evaluatedBy", description="Optional evaluator participant or service id."),
    ]
    reason_code: Annotated[
        str | None,
        Field(alias="reasonCode", description="Optional machine reason code."),
    ]
    verified_at_ms: Annotated[
        int | None,
        Field(
            alias="verifiedAtMs", description="Optional verification timestamp in Unix ms.", ge=0
        ),
    ]


class DiscussionOutcomeAxesSchema(StrictSchemaModel):
    """Four-axis deliberation outcome."""

    termination_axis: Annotated[
        str, Field(alias="terminationAxis", description="Termination reason axis.")
    ]
    issue_outcomes: Annotated[
        list[DiscussionIssueOutcomeSchema],
        Field(alias="issueOutcomes", description="Per-issue consensus and stance outcomes."),
    ]
    participation_completeness: Annotated[
        DiscussionParticipationCompletenessSchema,
        Field(alias="participationCompleteness", description="Participation completeness axis."),
    ]
    evidence_status: Annotated[
        WireDiscussionEvidenceStatus,
        Field(alias="evidenceStatus", description="Overall evidence status axis."),
    ]
    unreviewed_issue_ids: Annotated[
        list[str],
        Field(alias="unreviewedIssueIds", description="Issue identifiers left unreviewed."),
    ]
    unresolved_questions: Annotated[
        list[DiscussionUnresolvedQuestionSchema],
        Field(
            alias="unresolvedQuestions",
            description="Tracked cross-review questions remaining unresolved or partial.",
        ),
    ]
    evidence_receipts: Annotated[
        list[DiscussionEvidenceReceiptSchema],
        Field(
            alias="evidenceReceipts",
            description="Server-verified mechanical evidence and model-relation receipts.",
        ),
    ]


class DiscussionEpochArchiveSchema(StrictSchemaModel):
    """Finished continuation epoch whose deliberation state left the session-level fields."""

    epoch_number: Annotated[
        int, Field(alias="epochNumber", description="1-based number of the archived epoch.", ge=1)
    ]
    archived_at_ms: Annotated[
        int, Field(alias="archivedAtMs", description="Archive timestamp in Unix ms.", ge=0)
    ]
    issues: Annotated[
        list[DiscussionIssueSchema], Field(description="Issues of the archived epoch.")
    ]
    phase_plans: Annotated[
        list[DiscussionPhasePlanSchema],
        Field(alias="phasePlans", description="Phase plans of the archived epoch."),
    ]
    resolution_drafts: Annotated[
        list[DiscussionResolutionDraftSchema],
        Field(alias="resolutionDrafts", description="Resolution drafts of the archived epoch."),
    ]
    final_stances: Annotated[
        list[DiscussionFinalStanceSchema],
        Field(alias="finalStances", description="Final stances of the archived epoch."),
    ]
    outcome_axes: Annotated[
        DiscussionOutcomeAxesSchema | None,
        Field(alias="outcomeAxes", description="Authoritative outcome of the archived epoch."),
    ]


class DiscussionTurnAttributionSchema(StrictSchemaModel):
    """Multi-party turn attribution aligned with turns by turnSeq."""

    turn_seq: Annotated[int, Field(alias="turnSeq", description="1-based turn sequence.", ge=1)]
    participant_id: Annotated[
        str, Field(alias="participantId", description="Author participant id.")
    ]
    step_id: Annotated[str | None, Field(alias="stepId", description="Optional step id.")]
    phase_id: Annotated[str | None, Field(alias="phaseId", description="Optional phase id.")]
    baseline_id: Annotated[
        str | None, Field(alias="baselineId", description="Optional baseline id.")
    ]
    legacy_triad: Annotated[
        bool, Field(alias="legacyTriad", description="True for historical legacy 3-seat turns.")
    ]
    envelope_valid: Annotated[
        bool, Field(alias="envelopeValid", description="True if structured trailer parsed cleanly.")
    ]
    prose_text: Annotated[
        str | None, Field(alias="proseText", description="Prose body stripped of trailer JSON.")
    ]
    format_repaired: Annotated[
        bool, Field(alias="formatRepaired", description="True if bounded repair call succeeded.")
    ]


class DiscussionStepAttributionSchema(StrictSchemaModel):
    """Multi-party step attribution aligned with steps by stepIndex."""

    step_index: Annotated[int, Field(alias="stepIndex", description="Zero-based step index.", ge=0)]
    step_id: Annotated[str, Field(alias="stepId", description="Stable step identity.")]
    participant_id: Annotated[
        str, Field(alias="participantId", description="Assigned participant id.")
    ]
    phase_id: Annotated[str, Field(alias="phaseId", description="Phase identifier.")]
    phase_kind: Annotated[
        WireDiscussionPhaseKind,
        Field(alias="phaseKind", description="Closed deliberation phase kind."),
    ]
    required: Annotated[bool, Field(description="True when step is mandatory.")]
    parallel_group: Annotated[
        str | None,
        Field(alias="parallelGroup", description="Optional parallel execution group id."),
    ]
    baseline_id: Annotated[
        str | None, Field(alias="baselineId", description="Optional baseline id.")
    ]
    assigned_issue_ids: Annotated[
        list[str], Field(alias="assignedIssueIds", description="Issue ids assigned to this step.")
    ]
