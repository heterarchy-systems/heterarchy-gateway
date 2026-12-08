"""Closed wire dictionaries owned by the corresponding internal DAG-run DTOs."""

from uuid import UUID

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPreferenceResultDict,
    PrincipalIdentityDict,
    PrincipalIdentityResultDict,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunRevision,
    DagRunSnapshotAttempt,
    DagRunUInt8,
)
from app.orchestration.schema.types.orchestration_types import Int64, UInt32, UInt64
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunAcceptanceCriterionStatusEnum,
    DagRunEventAuthorKindEnum,
    DagRunMemberStateEnum,
    DagRunPanelSeatKindEnum,
    DagRunRoleKindEnum,
    DagRunStateEnum,
    DagRunVerdictOutcomeEnum,
    DagRunWorkspaceModeEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)


class DagRunDict(TypedDict, total=True, closed=True):
    """Typed canonical DAG-run projection."""

    dagRunId: UUID
    workspaceId: UUID
    title: str
    state: DagRunStateEnum
    executionPlan: ExecutionPlanKindEnum
    staffingPolicy: StaffingPolicyKindEnum
    maxMembers: UInt32
    maxSpawnDepth: DagRunUInt8
    maxTotalTurns: UInt64
    totalTurnsUsed: UInt64
    requiredVerifierQuorum: UInt32
    baselineCommitOid: str
    baselineTreeBlake3Hex: str
    convergedCommitOid: str | None
    convergedTreeBlake3Hex: str | None
    convergedDiffDigestHex: str | None
    settlementRequestId: UUID | None
    revision: DagRunRevision
    createdAtMs: Int64
    updatedAtMs: Int64
    replayed: bool
    excludedModels: list[str]
    teamId: UUID | None
    organizationId: UUID | None


class DagRunMemberIdentityDict(TypedDict, total=True, closed=True):
    """Typed three-axis identity projection for a DAG-run member."""

    profileId: UUID
    participantId: UUID
    principal: PrincipalIdentityResultDict


class DagRunMemberIdentityRequestDict(TypedDict, total=True, closed=True):
    """Primitive request fields for a member identity."""

    profileId: str
    participantId: str
    principal: PrincipalIdentityDict


class DagRunMemberDict(TypedDict, total=True, closed=True):
    """Typed canonical DAG-run member projection."""

    memberId: UUID
    dagRunId: UUID
    workspaceId: UUID
    rosterName: str
    roleKind: DagRunRoleKindEnum
    parentMemberId: UUID | None
    spawnDepth: DagRunUInt8
    workspaceMode: DagRunWorkspaceModeEnum
    worktreePath: str | None
    memberState: DagRunMemberStateEnum
    identity: DagRunMemberIdentityDict
    executionPreference: ExecutionPreferenceResultDict | None
    committedSeenSeq: UInt64
    inflightTargetSeq: UInt64
    queuedWakeSeq: UInt64
    activeSnapshotId: UUID | None
    latestSnapshotId: UUID | None
    latestSnapshotAttempt: DagRunSnapshotAttempt | None
    attemptEpoch: UInt64
    turnsUsed: UInt64
    lastOutputCommitOid: str | None
    lastOutputTreeBlake3Hex: str | None
    createdAtMs: Int64
    updatedAtMs: Int64


class DagRunEventDict(TypedDict, total=True, closed=True):
    """Typed canonical structured DAG-run event projection."""

    eventId: UUID
    workspaceId: UUID
    dagRunId: UUID
    seq: UInt64
    authorKind: DagRunEventAuthorKindEnum
    authorMemberId: UUID | None
    authorName: str
    authorEpoch: UInt64 | None
    body: str
    createdAtMs: Int64


class DagRunPanelSeatDict(TypedDict, total=True, closed=True):
    """Typed verification panel seat projection."""

    memberId: UUID
    seatKind: DagRunPanelSeatKindEnum
    assignedAtMs: Int64


class DagRunVerificationPanelDict(TypedDict, total=True, closed=True):
    """Typed verification panel projection."""

    panelId: UUID
    dagRunId: UUID
    workspaceId: UUID
    requiredQuorum: UInt32
    autoCreated: bool
    seats: list[DagRunPanelSeatDict]
    createdAtMs: Int64
    replayed: bool


class DagRunVerdictDict(TypedDict, total=True, closed=True):
    """Typed immutable verifier verdict projection."""

    verdictId: UUID
    requestId: UUID
    panelId: UUID
    dagRunId: UUID
    verifierMemberId: UUID
    outcome: DagRunVerdictOutcomeEnum
    reviewedDiffDigestHex: str
    rationale: str
    recordedAtMs: Int64
    replayed: bool


class DagRunConvergenceGateDict(TypedDict, total=True, closed=True):
    """Typed verifier quorum proof attached to convergence."""

    panelId: UUID
    dagRunId: UUID
    convergedDiffDigestHex: str
    requiredQuorum: UInt32
    acceptedVerdicts: list[DagRunVerdictDict]


class DagRunAcceptanceCriterionDict(TypedDict, total=True, closed=True):
    """Typed acceptance criterion evaluation projection on DAG-run inspection."""

    id: str
    text: str
    status: DagRunAcceptanceCriterionStatusEnum
    evidence: str | None
