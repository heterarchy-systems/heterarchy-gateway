"""Closed vocabularies and budgets for Console Discussion Arena BFF routes."""

from enum import IntEnum, StrEnum


class DiscussionSeatProviderEnum(StrEnum):
    """Supported CLI provider families for a Discussion participant seat."""

    CODEX = "codex"
    AGY = "agy"
    CLAUDE = "claude"


class DiscussionTurnRoleEnum(StrEnum):
    """Closed turn author roles inside persisted Discussion transcripts."""

    A = "a"
    MODERATOR = "moderator"
    B = "b"
    C = "c"
    D = "d"
    E = "e"
    HUMAN = "human"


class DiscussionRound1ModeEnum(StrEnum):
    """Closed Round 1 execution modes for 4-to-6-seat Roundtable discussions."""

    PARALLEL = "parallel"
    SEQUENTIAL = "sequential"


class DiscussionStatusEnum(StrEnum):
    """Closed lifecycle states for a Discussion Arena session."""

    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class DiscussionStepStatusEnum(StrEnum):
    """Closed execution states for one Discussion Arena pipeline step."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"


class DiscussionStreamEventEnum(StrEnum):
    """Closed SSE event names emitted by Discussion session streams."""

    SNAPSHOT = "snapshot"
    LIVE_EVENT = "live_event"
    DONE = "done"


class DiscussionPersonaRoleScopeEnum(StrEnum):
    """Closed target seat scopes for Discussion Arena personas."""

    ANY = "any"
    A = "a"
    MODERATOR = "moderator"
    B = "b"
    C = "c"
    D = "d"
    E = "e"
    TRIAD = "triad"
    DEBATER = "debater"
    PACK = "pack"


class DiscussionPackSeatKeyEnum(StrEnum):
    """Closed seat identifiers allowed inside Discussion Pack seat_configs entries."""

    MODERATOR = "moderator"
    A = "a"
    B = "b"
    C = "c"
    D = "d"
    E = "e"
    EXTRA_0 = "extra_0"
    EXTRA_1 = "extra_1"
    EXTRA_2 = "extra_2"
    EXTRA_3 = "extra_3"
    EXTRA_4 = "extra_4"
    EXTRA_5 = "extra_5"


class DiscussionSeatRoleEnum(StrEnum):
    """Seat role inside the unified multi-party Discussion engine."""

    DEBATER = "debater"
    MODERATOR = "moderator"


class DiscussionPhaseKindEnum(StrEnum):
    """Phase identifiers inside the v0.2 multi-party deliberation lifecycle."""

    PHASE_0_SETUP = "phase_0_setup"
    PHASE_1_OPENING = "phase_1_opening"
    PHASE_2_ISSUE_STRUCTURING = "phase_2_issue_structuring"
    PHASE_3_CROSS_REVIEW = "phase_3_cross_review"
    PHASE_3_5_RESOLUTION_DRAFT = "phase_3_5_resolution_draft"
    PHASE_4_FINAL_STANCE = "phase_4_final_stance"
    PHASE_5_SYNTHESIS = "phase_5_synthesis"


class DiscussionIssueCategoryEnum(StrEnum):
    """Structural issue category classified by the Moderator in Phase 2."""

    FACT_CONFLICT = "fact_conflict"
    CAUSAL_MODEL_DIFF = "causal_model_diff"
    ASSUMPTION_SCOPE_DIFF = "assumption_scope_diff"
    VALUE_CRITERIA_DIFF = "value_criteria_diff"
    MISSING_EVIDENCE = "missing_evidence"


class DiscussionIssueStatusEnum(StrEnum):
    """Lifecycle status of one tracked deliberation issue."""

    ACTIVE = "active"
    BACKLOG = "backlog"
    RESOLVED = "resolved"
    DEFERRED = "deferred"
    UNRESOLVED = "unresolved"


class DiscussionStanceKindEnum(StrEnum):
    """Explicit participant stance against a specific (issueId, draftRevision)."""

    SUPPORT = "support"
    CONDITIONAL_SUPPORT = "conditional_support"
    OPPOSE = "oppose"
    ABSTAIN = "abstain"
    NO_RESPONSE = "no_response"


class DiscussionEvidenceStatusEnum(StrEnum):
    """Evidence verification axis in the 4-axis outcome model."""

    SOURCE_VERIFIED = "source_verified"
    ATTACHMENT_CITED = "attachment_cited"
    CLAIM_COMPARED = "claim_compared"
    NUMERIC_CHECKED = "numeric_checked"
    UNVERIFIED = "unverified"
    NOT_APPLICABLE_VALUE = "not_applicable_value"


class DiscussionIssueConsensusGradeEnum(StrEnum):
    """Machine-checked consensus classification for one (issueId, draftRevision)."""

    UNANIMOUS_CONSENSUS = "unanimous_consensus"
    CONDITIONAL_CONVERGENCE = "conditional_convergence"
    REMAINING_DISAGREEMENT = "remaining_disagreement"
    MODERATOR_SYNTHESIS = "moderator_synthesis"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DiscussionInterventionKindEnum(StrEnum):
    """Intervention classification distinguishing general barrier vs premise override."""

    GENERAL = "general"
    PREMISE_OVERRIDE = "premise_override"


class DiscussionPremiseOverrideModeEnum(StrEnum):
    """Execution boundary mode when a PremiseOverride arrives mid-phase."""

    AFTER_CURRENT_PHASE = "after_current_phase"
    RESTART_PHASE_IMMEDIATELY = "restart_phase_immediately"


class DiscussionInterventionLifecycleEnum(StrEnum):
    """Three-stage intervention lifecycle surfaced to clients."""

    ACCEPTED = "accepted"
    APPLIED = "applied"
    REVIEWED = "reviewed"


class BuiltinModeratorPromptIdEnum(StrEnum):
    """Protected built-in Moderator system prompt protocol identifiers."""

    INQUIRY = "inquiry"
    COMPARISON = "comparison"
    IDEATION = "ideation"


class DiscussionPauseResolutionActionEnum(StrEnum):
    """Explicit user choice when resuming from paused response-required state."""

    RETRY = "retry"
    SWAP_MODEL_AND_RESUME = "swap_model_and_resume"
    DEFER_OBLIGATION_AND_CONTINUE = "defer_obligation_and_continue"
    FINISH_PARTIAL = "finish_partial"


class DiscussionRecommendedModeEnum(StrEnum):
    """Closed execution mode recommendations emitted by Moderator plan handoff."""

    DAG = "dag"


class DiscussionScheduleActionKindEnum(StrEnum):
    """Closed action kinds recommended by Moderator schedule handoff."""

    DISCUSSION = "discussion"
    CHAT = "chat"
    DAG = "dag"


class DiscussionScheduleTriggerKindEnum(StrEnum):
    """Closed trigger kinds recommended by Moderator schedule handoff."""

    ONCE = "once"
    CRON = "cron"


class DiscussionCitationKindEnum(StrEnum):
    """Closed citation target classifications verified by Discussion BFF."""

    FILE = "file"
    URL = "url"


class DiscussionCompactionSourceEnum(StrEnum):
    """Closed generator origins for persisted Discussion compaction entries."""

    AUTO = "auto"
    MODERATOR = "moderator"


class DiscussionTerminationReasonEnum(StrEnum):
    """Closed reasons describing how one Discussion epoch ended."""

    CONVERGED = "converged"
    MAX_ROUNDS_REACHED = "max_rounds_reached"
    USER_STOPPED = "user_stopped"
    FAILED = "failed"


class DiscussionConsensusOutcomeEnum(StrEnum):
    """Closed consensus classifications computed from epoch synthesis output."""

    EXPLICIT_CONSENSUS = "explicit_consensus"
    REMAINING_DISAGREEMENT = "remaining_disagreement"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DiscussionInterventionDispositionEnum(StrEnum):
    """Closed commit-order dispositions for persisted Discussion interventions."""

    CURRENT_EPOCH = "current_epoch"
    NEXT_EPOCH = "next_epoch"


class DiscussionAssistantRunStatusEnum(StrEnum):
    """Closed execution lifecycle statuses for backstage research assistant receipts."""

    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DiscussionQuestionStatusEnum(StrEnum):
    """Closed resolution statuses for tracked cross-review questions."""

    ANSWERED = "answered"
    PARTIAL = "partial"
    UNANSWERED = "unanswered"


class DiscussionMechanicalEvidenceStatusEnum(StrEnum):
    """Closed server-verified mechanical status values for evidence receipts."""

    LOCAL_HASH_VERIFIED = "local_hash_verified"
    REFERENCE_VALID = "reference_valid"
    UNVERIFIED_CLAIM = "unverified_claim"
    FETCH_OR_MATCH_FAILED = "fetch_or_match_failed"


class DiscussionEvidenceRelationEnum(StrEnum):
    """Closed model-evaluated claim-to-evidence relation classifications."""

    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    INSUFFICIENT = "insufficient"


class DiscussionContextPresetEnum(StrEnum):
    """Closed context window and skill budget presets for Discussion sessions."""

    STANDARD = "standard"
    DEEP = "deep"


class AutopilotCoverageAxisEnum(StrEnum):
    """Three mandatory axes evaluated before launching an autonomous DAG run."""

    MODIFICATION_SCOPE = "modification_scope"
    PRESERVATION_INVARIANTS = "preservation_invariants"
    ACCEPTANCE_CRITERIA = "acceptance_criteria"


class AutopilotCoverageStatusEnum(StrEnum):
    """Closed outcome statuses returned by the G1 autopilot coverage preflight gate."""

    COMPLETE = "complete"
    NEEDS_INTERVIEW = "needs_interview"
    SKIPPED_BY_EXPERT = "skipped_by_expert"


class DiscussionBudgetEnum(IntEnum):
    """Bounded byte, token, and timeout limits for Discussion BFF upstream pass-through."""

    MAX_EXCHANGE_RESPONSE_BYTES = 8_388_608
    MAX_EXCHANGE_REQUEST_BYTES = 4_194_304
    EXCHANGE_TIMEOUT_SECONDS = 15
    PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS = 1_800
    ALEXANDRIA_EXCHANGE_TIMEOUT_SECONDS = 30
    ALEXANDRIA_MAX_RESPONSE_BYTES = 2_097_152
    SSE_SEND_TIMEOUT_SECONDS = 15
    SSE_MAX_LINE_BYTES = 2_097_152
    SSE_MAX_FRAME_BYTES = 8_388_608
    MAX_CITATION_TARGETS = 128
    MAX_SNIPPET_SOURCE_BYTES = 2_097_152
    MAX_SNIPPET_WINDOW_LINES = 120
    SNIPPET_CONTEXT_LINES = 8
    MAX_ATTACHED_SKILLS = 32
    MAX_SKILL_INSTRUCTION_TOKENS = 16_000
    MAX_SKILL_INSTRUCTION_BYTES = 48_000
    STANDARD_PROMPT_TOKENS = 80_000
    STANDARD_PROMPT_BYTES = 240_000
    DEEP_PROMPT_TOKENS = 200_000
    DEEP_PROMPT_BYTES = 600_000
    STANDARD_SEAT_SKILL_TOKENS = 24_000
    DEEP_SEAT_SKILL_TOKENS = 48_000
    STANDARD_TOTAL_UNIQUE_SKILL_TOKENS = 96_000
    DEEP_TOTAL_UNIQUE_SKILL_TOKENS = 160_000
    MAX_SKILL_ID_CHARS = 200
    MAX_SKILL_SCAN_DEPTH = 3
    MAX_SKILL_FILE_READ_BYTES = 262_144
    MIN_TOTAL_CALL_BUDGET = 7
    MAX_TOTAL_CALL_BUDGET = 256
