"""Closed DAG-run vocabularies mirrored from Orchestration wire output."""

from enum import IntEnum, StrEnum
from typing import Final


class DagRunStateEnum(StrEnum):
    """Durable DAG-run lifecycle states."""

    ACTIVE = "ACTIVE"
    CONVERGING = "CONVERGING"
    CANDIDATE_READY = "CANDIDATE_READY"
    REPLAN_REQUESTED = "REPLAN_REQUESTED"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    SETTLED = "SETTLED"
    ABORTED = "ABORTED"


class DagRunRoleKindEnum(StrEnum):
    """Closed roles available to DAG-run members."""

    COORDINATOR = "COORDINATOR"
    RESEARCHER = "RESEARCHER"
    WORKER = "WORKER"
    HELPER = "HELPER"
    REVIEWER = "REVIEWER"
    VERIFIER = "VERIFIER"
    SYNTHESIZER = "SYNTHESIZER"
    MONITOR = "MONITOR"


class DagRunWorkspaceModeEnum(StrEnum):
    """Closed DAG-run member workspace isolation modes."""

    INHERIT = "INHERIT"
    SHARE = "SHARE"
    BRANCH = "BRANCH"


class DagRunMemberStateEnum(StrEnum):
    """Durable execution and wakeup states of a DAG-run member."""

    WAITING = "WAITING"
    WAKE_QUEUED = "WAKE_QUEUED"
    WORKING = "WORKING"
    SUSPENDED_QUOTA = "SUSPENDED_QUOTA"
    STOPPED = "STOPPED"
    KILLED = "KILLED"


class DagRunEventAuthorKindEnum(StrEnum):
    """Closed author kinds recorded on structured DAG-run events."""

    MEMBER = "MEMBER"
    SYSTEM = "SYSTEM"


class DagRunPanelSeatKindEnum(StrEnum):
    """Closed seat kinds in a DAG-run verification panel."""

    AUTHOR = "AUTHOR"
    VERIFIER = "VERIFIER"


class DagRunVerdictOutcomeEnum(StrEnum):
    """Canonical review verdict outcomes recorded by a DAG run."""

    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    NEEDS_CHANGES = "NEEDS_CHANGES"


class DagRunConvergenceTargetEnum(StrEnum):
    """Explicit targets for DAG-run convergence requests."""

    CANDIDATE_READY = "CANDIDATE_READY"
    SETTLED = "SETTLED"


class DagRunExecutionStyleEnum(StrEnum):
    """Execution strategies supported by the native autonomous DAG-run driver."""

    AUTONOMOUS = "AUTONOMOUS"
    STAGED_DAG_WAVES = "STAGED_DAG_WAVES"
    MANUAL_ROSTER = "MANUAL_ROSTER"


class DagRunDriverStatusEnum(StrEnum):
    """Live runtime states reported for an Orchestration autonomous DAG-run driver."""

    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    IDLE = "IDLE"


class DagRunTerminalDispositionEnum(StrEnum):
    """Terminal synthesis dispositions reported by the autonomous DAG-run driver."""

    DELIVERED = "DELIVERED"
    NEEDS_USER_DECISION = "NEEDS_USER_DECISION"
    HOLD_UNRESOLVED = "HOLD_UNRESOLVED"


class DagRunLaunchSlotRoleEnum(StrEnum):
    """Closed member roles accepted in autonomous DAG-run launch slot overrides."""

    COORDINATOR = "COORDINATOR"
    RESEARCHER = "RESEARCHER"
    WORKER = "WORKER"
    REVIEWER = "REVIEWER"
    VERIFIER = "VERIFIER"
    SYNTHESIZER = "SYNTHESIZER"
    HELPER = "HELPER"


class DagRunTaskLaneEnum(StrEnum):
    """Closed task-lane routing hints accepted by autonomous DAG-run launch."""

    DEEP_ARCHITECTURE = "deep_architecture"
    VISUAL_UI = "visual_ui"
    QUICK_FIX = "quick_fix"
    SECURITY_AUDIT = "security_audit"
    RESEARCH_SYNTHESIS = "research_synthesis"


class DagRunLaunchSlotProviderEnum(StrEnum):
    """Closed CLI provider values accepted in autonomous DAG-run launch slot overrides."""

    CODEX = "codex"
    AGY = "agy"
    CLAUDE = "claude"
    AUTO = "auto"


class DagRunAcceptanceCriterionStatusEnum(StrEnum):
    """Closed evaluation states reported for one DAG-run acceptance criterion."""

    PENDING = "PENDING"
    MET = "MET"
    UNMET = "UNMET"
    UNOBSERVED = "UNOBSERVED"


class DagRunReviewerVerdictEnum(StrEnum):
    """Closed Reviewer fast-fail verdict states inside a bounded convergence round."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"


class DagRunVerifierOutcomeEnum(StrEnum):
    """Closed Verifier mechanical outcome states inside a bounded convergence round."""

    PENDING = "PENDING"
    SKIPPED_FAST_FAIL = "SKIPPED_FAST_FAIL"
    PASSED = "PASSED"
    FAILED = "FAILED"
    UNOBSERVED = "UNOBSERVED"


class DagRunCircuitTrippedKindEnum(StrEnum):
    """Closed loop-termination circuit breaker classifications for bounded convergence."""

    NONE = "NONE"
    MAX_ROUNDS_EXCEEDED = "MAX_ROUNDS_EXCEEDED"
    OSCILLATION_DETECTED = "OSCILLATION_DETECTED"
    SPIN_DETECTED = "SPIN_DETECTED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"


class DagRunContextPackStatusEnum(StrEnum):
    """Closed assembly outcomes for G3 turn-start context pack preparation."""

    COMPLETE = "complete"
    PARTIAL_DEGRADED = "partial_degraded"
    DEGRADED_EMPTY = "degraded_empty"


class DagRunContextPackDegradedSourceEnum(StrEnum):
    """Auxiliary channels whose timeout or unavailability degrades fail-open during G3."""

    CODEGRAPH = "codegraph"
    ALEXANDRIA = "alexandria"


class DagRunContextPackDeliveryStatusEnum(StrEnum):
    """Per-entry deduplication classification relative to previouslyDelivered hashes."""

    NEW = "new"
    CHANGED = "changed"
    ALREADY_DELIVERED = "already_delivered"


class DagRunContextPackBudgetEnum(IntEnum):
    """Strict UTF-8 byte caps, record bounds, and 1.5s fail-open limits for G3 context packs."""

    MAX_CODEGRAPH_SLICE_BYTES = 12_000
    MAX_ALEXANDRIA_BRIEF_BYTES = 16_000
    MAX_ALEXANDRIA_RECORDS = 8
    UPSTREAM_TIMEOUT_MS = 1_500
    MAX_ALEXANDRIA_RESPONSE_BYTES = 262_144
    MAX_PATH_SEEDS = 32
    MAX_PREVIOUSLY_DELIVERED = 128
    MAX_SIGNATURES_PER_SEED = 12
    MAX_HOP_RELATIONS = 24
    MAX_AFFECTED_TESTS = 32


class DagRunBudgetEnum(IntEnum):
    """Bounded character and count limits for DAG-run wire fields."""

    MAX_TERMINAL_SUMMARY_CHARS = 32_768
    MAX_ACCEPTANCE_CRITERIA = 12
    MAX_ACCEPTANCE_CRITERION_TEXT_CHARS = 400
    MAX_DAG_RUN_MCP_SERVERS = 16
    MAX_DAG_RUN_SCOPED_REPOSITORIES = 32
    MAX_DAG_RUN_SCOPED_UNTRACKED_PATHS = 4_096


MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS: Final[int] = int(DagRunBudgetEnum.MAX_TERMINAL_SUMMARY_CHARS)
MAX_DAG_RUN_ACCEPTANCE_CRITERIA: Final[int] = int(DagRunBudgetEnum.MAX_ACCEPTANCE_CRITERIA)
MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS: Final[int] = int(
    DagRunBudgetEnum.MAX_ACCEPTANCE_CRITERION_TEXT_CHARS
)
MAX_DAG_RUN_MCP_SERVERS: Final[int] = int(DagRunBudgetEnum.MAX_DAG_RUN_MCP_SERVERS)
MAX_DAG_RUN_SCOPED_REPOSITORIES: Final[int] = int(DagRunBudgetEnum.MAX_DAG_RUN_SCOPED_REPOSITORIES)
MAX_DAG_RUN_SCOPED_UNTRACKED_PATHS: Final[int] = int(
    DagRunBudgetEnum.MAX_DAG_RUN_SCOPED_UNTRACKED_PATHS
)


class DagSettlementModeEnum(StrEnum):
    """Execution and settlement contract lane mirrored from Orchestration."""

    FORGE_WORKTREE_COMMIT = "FORGE_WORKTREE_COMMIT"
    STRUCTURED_DECISION_RECEIPT = "STRUCTURED_DECISION_RECEIPT"


class SeatCriticalityEnum(StrEnum):
    """Authority and failure-blast-radius classification for a DAG agent slot."""

    EFFECTOR = "EFFECTOR"
    GATING = "GATING"
    CORROBORATING = "CORROBORATING"
    ADVISORY = "ADVISORY"


class SettlementQualityEnum(StrEnum):
    """Completeness classification reported for a settled DAG run."""

    FULL = "FULL"
    DEGRADED_PARTIAL_ROSTER = "DEGRADED_PARTIAL_ROSTER"
    INDETERMINATE = "INDETERMINATE"


class DagRunEscalationReasonCodeEnum(StrEnum):
    """First-class reason classifications for persistent HUMAN_REVIEW escalations."""

    GATING_SEAT_FAILED = "GATING_SEAT_FAILED"
    EFFECTOR_INDETERMINATE = "EFFECTOR_INDETERMINATE"
    VERIFIER_VETO_HARD_BOUNDARY = "VERIFIER_VETO_HARD_BOUNDARY"
    NODE_ATTEMPT_BUDGET_EXHAUSTED = "NODE_ATTEMPT_BUDGET_EXHAUSTED"
    REPLAN_BUDGET_EXHAUSTED = "REPLAN_BUDGET_EXHAUSTED"
    DISALLOWED_DEGRADED_ACTION_RISK = "DISALLOWED_DEGRADED_ACTION_RISK"
    COORDINATOR_HOLD_UNRESOLVED = "COORDINATOR_HOLD_UNRESOLVED"
    COORDINATOR_ESCALATE_OWNER_DECISION = "COORDINATOR_ESCALATE_OWNER_DECISION"
    MALFORMED_DECISION_RECEIPT = "MALFORMED_DECISION_RECEIPT"
    MANUAL_PAUSE_REQUESTED = "MANUAL_PAUSE_REQUESTED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"


class EscalationLifecycleStatusEnum(StrEnum):
    """Lifecycle states of a persisted HUMAN_REVIEW escalation record."""

    OPEN = "OPEN"
    RESOLVED_RESUMED = "RESOLVED_RESUMED"
    RESOLVED_ABORTED = "RESOLVED_ABORTED"
    RESOLVED_SETTLED = "RESOLVED_SETTLED"
