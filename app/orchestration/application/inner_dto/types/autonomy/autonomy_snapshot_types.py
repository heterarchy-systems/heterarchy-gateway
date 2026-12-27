"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.autonomy_types import (
    DagRevision,
    SignedInt32,
    UnixTimestampMs,
    UnsignedRevision,
    WorkAttempt,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    LaunchLedgerStatusEnum,
    LaunchUnknownReasonEnum,
)


class ProcessOwnershipDict(TypedDict, total=True, closed=True):
    """Operating-system process-group ownership witness dictionary."""

    pid: UInt32
    pgid: UInt32
    startTime: str
    bootId: str


class LaunchLedgerStateDict(TypedDict, total=True, closed=True):
    """Launch-ledger state dictionary with explicit nullable observations."""

    status: LaunchLedgerStatusEnum
    ownership: ProcessOwnershipDict | None
    exitCode: SignedInt32 | None
    unknownReason: LaunchUnknownReasonEnum | None
    observedAtMs: UnixTimestampMs | None


class LaunchLedgerRecordDict(TypedDict, total=True, closed=True):
    """Complete durable execution launch-ledger record dictionary."""

    snapshotId: str
    workspaceId: str
    goalId: str
    dagRevision: DagRevision
    nodeId: str
    assignmentId: str
    attempt: WorkAttempt
    state: LaunchLedgerStateDict
    revision: UnsignedRevision
    updatedAtMs: UnixTimestampMs


class ExecutionSnapshotQueryResponseDict(TypedDict, total=True, closed=True):
    """Exact execution attempt query response with normalized record absence."""

    workspaceId: str
    goalId: str
    dagRevision: DagRevision
    nodeId: str
    assignmentId: str
    attempt: WorkAttempt
    record: LaunchLedgerRecordDict | None


class PurgeExecutionSnapshotsRequestDict(TypedDict, total=True, closed=True):
    """Closed wire request for purging retained execution snapshot outputs."""

    snapshotIds: list[str]
    dagRunId: str | None


class PurgeExecutionSnapshotsResponseDict(TypedDict, total=True, closed=True):
    """Closed wire receipt reporting how many execution snapshot outputs were purged."""

    purgedCount: UInt64
