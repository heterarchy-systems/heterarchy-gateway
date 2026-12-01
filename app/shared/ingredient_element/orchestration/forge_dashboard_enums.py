"""Closed wire vocabularies for the Forge dashboard read surface."""

from enum import StrEnum


class ForgeGoalStatusKindEnum(StrEnum):
    """Forge Goal lifecycle statuses returned to the CEO dashboard."""

    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ForgeGoalVerificationKindEnum(StrEnum):
    """Forge Goal verification requirement kinds."""

    EXECUTION_SUCCEEDED = "execution_succeeded"
    FILE_PRESENT = "file_present"
    CHANGE_SET_SEALED = "change_set_sealed"
    CHECKPOINT_READY = "checkpoint_ready"


class DashboardDagSourceStateEnum(StrEnum):
    """Freshness state of the exact Orchestration source observation."""

    CURRENT = "current"
    UNKNOWN = "unknown"
    STALE = "stale"


class DashboardDagNodeStatusEnum(StrEnum):
    """Observed execution status for a DAG node."""

    PENDING = "pending"
    RUNNING = "running"
    STOPPED = "stopped"
    VERIFIED = "verified"
    FAILED = "failed"
    UNKNOWN = "unknown"


class CanonicalDagStatusEnum(StrEnum):
    """Canonical settlement status, separate from process completion."""

    PENDING = "pending"
    SETTLED = "settled"
    UNKNOWN = "unknown"
