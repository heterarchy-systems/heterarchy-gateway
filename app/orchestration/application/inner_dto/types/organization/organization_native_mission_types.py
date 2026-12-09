"""Closed wire dictionaries owned by native Organization Mission internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationTeamLeadershipDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_mission_types import (
    MissionObligationStars,
    MissionObligationWeight,
    MissionWeightSum,
    NonNegativeMissionRevision,
    PositiveMissionRevision,
)


class OrganizationMissionCreateRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase Mission create command."""

    requestId: str
    missionId: str
    purpose: str


class OrganizationMissionCloseRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase Mission close command."""

    requestId: str


class OrganizationMissionObligationInputDict(TypedDict, total=True, closed=True):
    """Complete camelCase pre-declared obligation of one plan version."""

    obligationId: str
    assigneeParticipationId: str
    weight: MissionObligationStars
    acceptanceCriteria: str


class OrganizationMissionPlanPublishRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase evaluation plan publish command."""

    requestId: str
    planId: str
    expectedPlanRevision: NonNegativeMissionRevision
    t1SubmissionCutoffMs: TimestampMs
    t2CheckpointMs: TimestampMs
    candidateParticipationIds: list[str]
    obligations: list[OrganizationMissionObligationInputDict]


class OrganizationMissionPlanStartRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase evaluation plan start command."""

    requestId: str
    expectedPlanRevision: PositiveMissionRevision


class OrganizationMissionSubmissionRecordRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase obligation submission command."""

    requestId: str
    submissionId: str
    obligationId: str
    summary: str
    dagRunId: str | None


class OrganizationMissionVerdictRecordRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase obligation verdict command."""

    requestId: str
    verdictId: str
    obligationId: str
    expectedVerdictSequence: NonNegativeMissionRevision
    verdict: str
    submissionId: str | None
    verifierParticipationId: str
    rationale: str


class OrganizationMissionCandidateResponseRecordRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase candidate response command."""

    requestId: str
    response: str


class OrganizationMissionCandidateEvidenceRecordRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase candidate evidence command."""

    requestId: str
    evidenceId: str
    kind: str
    summary: str
    submissionId: str | None
    dagRunId: str | None


class OrganizationMissionDispositionEvaluateRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase disposition evaluate command."""

    requestId: str
    dispositionId: str
    expectedFactRevision: PositiveMissionRevision
    expectedLeadershipRevision: PositiveMissionRevision
    revalidatedEligibleCandidateIds: list[str] | None


class OrganizationMissionDispositionReplanRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase disposition replan command."""

    requestId: str
    dispositionId: str
    expectedFactRevision: PositiveMissionRevision
    reason: str


class OrganizationMissionSubmissionDict(TypedDict, total=True, closed=True):
    """Complete camelCase obligation submission dictionary."""

    submissionId: str
    summary: str
    dagRunId: str | None
    submittedAtMs: TimestampMs
    late: bool


class OrganizationMissionVerdictDict(TypedDict, total=True, closed=True):
    """Complete camelCase obligation verdict dictionary."""

    verdictId: str
    sequence: PositiveMissionRevision
    verdict: str
    submissionId: str | None
    verifierParticipationId: str
    verifierProfileId: str
    rationale: str
    recordedAtMs: TimestampMs


class OrganizationMissionObligationDict(TypedDict, total=True, closed=True):
    """Complete camelCase obligation dictionary."""

    obligationId: str
    assigneeParticipationId: str
    assigneeProfileId: str
    weight: MissionObligationWeight
    acceptanceCriteria: str
    dueAtMs: TimestampMs
    status: str
    verdictSequence: NonNegativeMissionRevision
    submissions: list[OrganizationMissionSubmissionDict]
    verdicts: list[OrganizationMissionVerdictDict]


class OrganizationMissionCandidateEvidenceDict(TypedDict, total=True, closed=True):
    """Complete camelCase candidate evidence dictionary."""

    evidenceId: str
    kind: str
    summary: str
    submissionId: str | None
    dagRunId: str | None
    recordedAtMs: TimestampMs


class OrganizationMissionCandidateDict(TypedDict, total=True, closed=True):
    """Complete camelCase leadership candidate dictionary."""

    participationId: str
    profileId: str
    joined: bool
    recordedResponse: str | None
    effectiveResponse: str
    evidence: list[OrganizationMissionCandidateEvidenceDict]


class OrganizationMissionPerformanceDict(TypedDict, total=True, closed=True):
    """Complete camelCase exact performance weights dictionary."""

    acceptedWeight: MissionWeightSum
    obligationWeight: MissionWeightSum
    pendingWeight: MissionWeightSum
    state: str


class OrganizationMissionMemberPerformanceDict(TypedDict, total=True, closed=True):
    """Complete camelCase per-member performance ledger row."""

    participationId: str
    profileId: str
    joined: bool
    candidate: bool
    performance: OrganizationMissionPerformanceDict


class OrganizationMissionDispositionMemberDict(TypedDict, total=True, closed=True):
    """Complete camelCase immutable disposition member snapshot."""

    participationId: str
    candidate: bool
    effectiveResponse: str | None
    substantiveWorkEvidenceId: str | None
    qualificationEvidenceId: str | None
    tied: bool
    performance: OrganizationMissionPerformanceDict


class OrganizationMissionDispositionDict(TypedDict, total=True, closed=True):
    """Complete camelCase plan disposition dictionary."""

    dispositionId: str
    sequence: PositiveMissionRevision
    kind: str
    factRevision: PositiveMissionRevision
    leadershipRevisionBefore: PositiveMissionRevision
    leadershipRevisionAfter: PositiveMissionRevision | None
    meritOutcome: str | None
    selectedParticipationId: str | None
    holdReason: str | None
    holdCandidateParticipationId: str | None
    leaderlessReason: str | None
    tiedCandidateParticipationIds: list[str]
    revalidated: bool
    reason: str | None
    members: list[OrganizationMissionDispositionMemberDict]
    recordedAtMs: TimestampMs


class OrganizationMissionPlanDict(TypedDict, total=True, closed=True):
    """Complete camelCase evaluation plan dictionary."""

    planId: str
    state: str
    revision: PositiveMissionRevision
    t0CommitAtMs: TimestampMs
    t1SubmissionCutoffMs: TimestampMs
    t2CheckpointMs: TimestampMs
    startedAtMs: TimestampMs | None
    factRevision: NonNegativeMissionRevision
    candidates: list[OrganizationMissionCandidateDict]
    obligations: list[OrganizationMissionObligationDict]
    ledger: list[OrganizationMissionMemberPerformanceDict]
    dispositions: list[OrganizationMissionDispositionDict]


class OrganizationMissionDict(TypedDict, total=True, closed=True):
    """Complete camelCase Mission dictionary."""

    missionId: str
    organizationId: str
    teamId: str
    purpose: str
    state: str
    closeReason: str | None
    revision: PositiveMissionRevision
    createdAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    plan: OrganizationMissionPlanDict | None


class OrganizationMissionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Mission list row dictionary."""

    missionId: str
    purpose: str
    state: str
    closeReason: str | None
    createdAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    planState: str | None
    latestDispositionKind: str | None
    meritOutcome: str | None


class OrganizationMissionMutationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Mission command response dictionary."""

    mission: OrganizationMissionDict
    leadership: OrganizationTeamLeadershipDict
    replayed: bool


class OrganizationMissionListResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team Mission list response dictionary."""

    teamId: str
    leadership: OrganizationTeamLeadershipDict
    missions: list[OrganizationMissionSummaryDict]


class OrganizationMissionReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase single Mission read response dictionary."""

    mission: OrganizationMissionDict
