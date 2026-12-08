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
    WORKER = "WORKER"
    HELPER = "HELPER"
    VERIFIER = "VERIFIER"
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
    WORKER = "WORKER"
    VERIFIER = "VERIFIER"
    HELPER = "HELPER"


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


class DagRunBudgetEnum(IntEnum):
    """Bounded character and count limits for DAG-run wire fields."""

    MAX_TERMINAL_SUMMARY_CHARS = 32_768
    MAX_ACCEPTANCE_CRITERIA = 12
    MAX_ACCEPTANCE_CRITERION_TEXT_CHARS = 400


MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS: Final[int] = int(DagRunBudgetEnum.MAX_TERMINAL_SUMMARY_CHARS)
MAX_DAG_RUN_ACCEPTANCE_CRITERIA: Final[int] = int(DagRunBudgetEnum.MAX_ACCEPTANCE_CRITERIA)
MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS: Final[int] = int(
    DagRunBudgetEnum.MAX_ACCEPTANCE_CRITERION_TEXT_CHARS
)
