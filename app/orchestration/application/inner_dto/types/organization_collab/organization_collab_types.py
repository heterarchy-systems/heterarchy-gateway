"""Closed wire dictionaries owned by 2-tier Organization Collaboration DTOs."""

from typing import NotRequired

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.dag_run.dag_run_driver_types import (
    LaunchDagRunMcpServerRequestDict,
    LaunchDagRunScopedSourceDict,
)
from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPermissionsDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_collab_types import (
    NonNegativeCollabCount,
    PositiveCollabCount,
)


class OrganizationCollabCandidateIntentDict(TypedDict, total=True, closed=True):
    """Exact operator-selected author, target, lease and source scope forwarded to Orchestration."""

    teamId: str
    memberProfileId: str
    activityId: str
    goalId: str
    expectedGoalRevision: int
    dagRevision: int
    nodeId: str
    expectedNodeRevision: int
    writerLeaseId: str
    expectedWriterLeaseRevision: int
    expectedAgentRevision: int
    scopedSource: LaunchDagRunScopedSourceDict
    allowedPaths: list[str]


class OrganizationCollabLaunchRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase launch command forwarded to Orchestration."""

    requestId: str
    workspaceId: str
    prompt: str
    ceoFullDelegation: bool
    title: NotRequired[str]
    teamIds: NotRequired[list[str]]
    maxPeerRejectionRounds: NotRequired[int]
    permissions: NotRequired[ExecutionPermissionsDict]
    defaultWorktreePath: NotRequired[str]
    mcpServers: NotRequired[list[LaunchDagRunMcpServerRequestDict]]
    candidateIntents: NotRequired[list[OrganizationCollabCandidateIntentDict]]


class OrganizationCollabSessionDict(TypedDict, total=True, closed=True):
    """Complete camelCase 2-tier Organization collaboration session projection."""

    collabSessionId: str
    organizationId: str
    workspaceId: str
    requestId: str
    title: str
    prompt: str
    state: str
    selectionMode: str
    selectedTeamIds: list[str]
    ceoFullDelegation: bool
    maxPeerRejectionRounds: NonNegativeCollabCount
    peerRejectionCount: NonNegativeCollabCount
    humanReviewReason: str | None
    ownerInboxItemId: str | None
    createdAtMs: TimestampMs
    updatedAtMs: TimestampMs


class OrganizationCollabTeamRunDict(TypedDict, total=True, closed=True):
    """Complete camelCase child team DAG-run binding inside a collaboration session."""

    teamRunOrdinal: PositiveCollabCount
    teamId: str
    teamName: str
    dagRunId: str
    attemptRound: NonNegativeCollabCount
    runState: str
    worktreeRef: str | None
    promotedCommitOid: str | None
    startedAtMs: TimestampMs
    settledAtMs: TimestampMs | None


class OrganizationCollabPacketDict(TypedDict, total=True, closed=True):
    """Complete camelCase official external packet recorded in a collaboration session."""

    packetId: str
    collabSessionId: str
    seq: NonNegativeCollabCount
    packetKind: str
    sourceDagRunId: str | None
    fromUnitKind: str
    fromTeamId: str | None
    fromDisplayName: str
    toUnitKind: str
    toTeamId: str | None
    toDisplayName: str
    summary: str
    bodyMarkdown: str
    decisionRequest: str | None
    riskAndStatus: str | None
    acceptanceCriteria: list[str]
    worktreeSnapshotOid: str | None
    createdAtMs: TimestampMs


class OrganizationCollabDelegatedReceiptDict(TypedDict, total=True, closed=True):
    """Complete camelCase CEO full-delegation decision receipt."""

    receiptId: str
    collabSessionId: str
    seq: NonNegativeCollabCount
    triggerReason: str
    decisionSummary: str
    rationaleMarkdown: str
    withinWorkspaceSandbox: bool
    recordedAtMs: TimestampMs


class OrganizationCollabListResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase collaboration session list response."""

    sessions: list[OrganizationCollabSessionDict]


class OrganizationCollabInspectionResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase full collaboration session inspection response."""

    session: OrganizationCollabSessionDict
    teamRuns: list[OrganizationCollabTeamRunDict]
    packets: list[OrganizationCollabPacketDict]
    delegatedReceipts: list[OrganizationCollabDelegatedReceiptDict]


class DeleteOrganizationCollabResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase 2-tier collaboration hard-delete receipt dictionary."""

    organizationId: str
    collabSessionId: str
    deleted: bool
    deletedDagRunIds: list[str]
