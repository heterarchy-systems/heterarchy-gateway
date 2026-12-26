"""Closed wire dictionaries owned by the corresponding internal DAG-run turn DTOs."""

from uuid import UUID

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_snapshot_types import (
    LaunchLedgerRecordDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunEventDict,
    DagRunMemberDict,
)
from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPermissionsDict,
    ExecutionPreferenceDict,
    ExecutionPreferenceResultDict,
    ExecutionTimeoutsDict,
    McpGrantDict,
)
from app.orchestration.schema.types.autonomy_types import (
    DagRevision,
    PositiveInt64,
    SignedInt32,
    UnixTimestampMs,
    WorkAttempt,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64


class DispatchDagRunTurnRequestDict(TypedDict, total=True, closed=True):
    """Closed wire request for one supervised DAG-run dispatch."""

    snapshotRequestId: str
    snapshotId: str
    activityId: str
    defaultWorktreePath: str
    leaseId: str
    leaseRevision: PositiveInt64
    leaseExpiresAtMs: UnixTimestampMs
    mcpGrant: McpGrantDict | None
    permissions: ExecutionPermissionsDict
    timeouts: ExecutionTimeoutsDict
    dispatchedAtMs: UnixTimestampMs | None
    cleanExitOutputCommitOid: str | None
    cleanExitOutputTreeBlake3Hex: str | None
    allowSubagents: bool


class SwitchDagRunMemberModelRequestDict(TypedDict, total=True, closed=True):
    """Closed wire request for a DAG-run member Profile switch."""

    newProfileId: str | None
    requestId: str | None
    profileId: str | None
    expectedProfileRevision: PositiveInt64 | None
    newPreference: ExecutionPreferenceDict | None


class DagRunClaimedTurnBatchDict(TypedDict, total=True, closed=True):
    """Closed canonical coalesced claimed turn batch result."""

    dagRunId: UUID
    member: DagRunMemberDict
    snapshotId: UUID
    committedSeenSeq: UInt64
    inflightTargetSeq: UInt64
    events: list[DagRunEventDict]
    totalBodyBytes: UInt64


class CommittedExecutionSnapshotDict(TypedDict, total=True, closed=True):
    """Closed immutable dispatch execution snapshot result."""

    snapshotId: UUID
    workspaceId: UUID
    goalId: UUID
    dagRevision: DagRevision
    nodeId: UUID
    assignmentId: UUID
    attempt: WorkAttempt
    activityId: UUID
    profileId: UUID
    profileRevision: PositiveInt64
    resolvedEngine: str
    resolvedModel: str
    resolvedReasoning: str | None
    rolePromptDigestHex: str | None
    worktreePath: str
    leaseId: UUID
    leaseRevision: UInt64
    leaseExpiresAtMs: UnixTimestampMs
    mcpGrant: McpGrantDict | None
    permissions: ExecutionPermissionsDict
    timeouts: ExecutionTimeoutsDict
    committedAtMs: UnixTimestampMs


class DispatchedTurnSupervisionDict(TypedDict, total=True, closed=True):
    """Closed process supervision and launch-ledger result."""

    status: str
    ledger: LaunchLedgerRecordDict
    exitCode: SignedInt32 | None
    termination: str | None
    unknownReason: str | None


class ModelAutoFailoverReceiptDict(TypedDict, total=True, closed=True):
    """Closed automatic model-failover receipt."""

    workspaceId: UUID
    dagRunId: UUID
    memberId: UUID
    rosterName: str
    fromProvider: str
    fromModelId: str
    toProvider: str
    toModelId: str
    toEffect: str
    failureKind: str
    cooldownUntilMs: UnixTimestampMs
    switchOrdinalForTurn: UInt32
    preservedCommittedSeenSeq: UInt64
    switchedAtMs: UnixTimestampMs


class DispatchedTurnDispositionDict(TypedDict, total=True, closed=True):
    """Closed source-owned member disposition result."""

    kind: str
    member: DagRunMemberDict
    exitCode: SignedInt32 | None
    timedOut: bool
    autoFailoverReceipt: ModelAutoFailoverReceiptDict | None


class DispatchDagRunTurnResponseDict(TypedDict, total=True, closed=True):
    """Closed full DAG-run dispatch result."""

    claimedBatch: DagRunClaimedTurnBatchDict
    committedSnapshot: CommittedExecutionSnapshotDict
    supervision: DispatchedTurnSupervisionDict
    disposition: DispatchedTurnDispositionDict
    usedParentSpawnerSlot: bool


class DagRunModelSwitchResponseDict(TypedDict, total=True, closed=True):
    """Closed result for a DAG-run member Profile switch."""

    member: DagRunMemberDict
    profileId: UUID
    profileRevision: PositiveInt64
    resolvedPreference: ExecutionPreferenceResultDict
