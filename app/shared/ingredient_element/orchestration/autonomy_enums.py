"""Closed wire vocabularies for Orchestration autonomy contracts."""

from enum import IntEnum, StrEnum


class ExecutionSnapshotQueryFieldEnum(StrEnum):
    """Wire fields echoed by an execution snapshot readback."""

    WORKSPACE_ID = "workspaceId"
    GOAL_ID = "goalId"
    DAG_REVISION = "dagRevision"
    NODE_ID = "nodeId"
    ASSIGNMENT_ID = "assignmentId"
    ATTEMPT = "attempt"
    RECORD = "record"


class ReviewVerdictOutcomeEnum(StrEnum):
    """Accepted outcomes for an independent reviewer verdict."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_CHANGES = "needs_changes"


class LaunchLedgerStatusEnum(StrEnum):
    """Recorded states of an execution snapshot launch-ledger row."""

    PREPARED = "PREPARED"
    NOT_STARTED = "NOT_STARTED"
    SPAWNED = "SPAWNED"
    EXITED = "EXITED"
    UNKNOWN = "UNKNOWN"


class LaunchUnknownReasonEnum(StrEnum):
    """Closed source reasons for unknown launch-ledger execution states."""

    BOOT_RECOVERY_AFTER_SPAWN = "BOOT_RECOVERY_AFTER_SPAWN"
    EXECUTION_TIMED_OUT = "EXECUTION_TIMED_OUT"
    OWNERSHIP_MISMATCH = "OWNERSHIP_MISMATCH"
    FORCED_TERMINATION = "FORCED_TERMINATION"


class SnapshotOutputQueryFieldEnum(StrEnum):
    """Additional query parameter accepted by snapshot output-stream route."""

    FROM_OFFSET = "fromOffset"


class SnapshotOutputStreamEventEnum(StrEnum):
    """SSE event names emitted by the execution-snapshot output stream."""

    SNAPSHOT_PREFIX = "snapshot_prefix"
    DELTA = "delta"
    COMPLETED = "completed"


class SnapshotOutputRelayItemKindEnum(StrEnum):
    """Internal queue frame variants for the bounded snapshot output relay."""

    DELTA = "delta"
    COMPLETED = "completed"


class SnapshotOutputStreamLimitEnum(IntEnum):
    """Bounded resource budgets for the snapshot catch-up and tail relay."""

    MAX_STREAMS = 128
    MAX_BUFFER_BYTES = 1_048_576
    MAX_FRAME_BYTES = 16_384
    QUEUE_MAX_EVENTS = 64
    SEND_TIMEOUT_MS = 30_000
