"""Closed wire dictionaries owned by native Organization governance internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationTeamLeadershipDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    MotionBallotSequence,
    MotionElectorateCount,
    MotionMinimumYesVotes,
    MotionPerformanceWeight,
    MotionRegisteredMemberCount,
    MotionRequiredQuorum,
    MotionRevision,
    MotionVoteCount,
    SelectionRound,
    SuccessorPolicyThreshold,
)
from app.orchestration.schema.types.organization_types import PositiveOrganizationRevision


class OrganizationRecallOpenRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall open command."""

    requestId: str
    motionId: str
    expectedLeadershipRevision: PositiveOrganizationRevision


class OrganizationMotionBallotRecordRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase ballot record command."""

    requestId: str
    voterParticipationId: str
    choice: str


class OrganizationMotionCloseRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase motion close command."""

    requestId: str
    expectedLeadershipRevision: PositiveOrganizationRevision


class OrganizationSuccessorAdvanceRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor advance command."""

    requestId: str


class OrganizationOwnerDecisionResolveRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase owner decision resolve command."""

    requestId: str
    resolution: str


class OrganizationMotionTallyDict(TypedDict, total=True, closed=True):
    """Complete camelCase motion tally dictionary."""

    yesCount: MotionVoteCount
    noCount: MotionVoteCount
    abstainCount: MotionVoteCount
    absentCount: MotionVoteCount


class OrganizationMotionRosterEntryDict(TypedDict, total=True, closed=True):
    """Complete camelCase frozen roster entry dictionary."""

    participationId: str
    profileId: str
    joinedAtMs: TimestampMs
    joined: bool
    position: str
    eligibility: str
    performanceDispositionId: str | None
    acceptedWeight: MotionPerformanceWeight | None
    obligationWeight: MotionPerformanceWeight | None


class OrganizationMotionBallotDict(TypedDict, total=True, closed=True):
    """Complete camelCase ballot dictionary."""

    voterParticipationId: str
    voterProfileId: str
    sequence: MotionBallotSequence
    choice: str
    recordedAtMs: TimestampMs


class OrganizationMotionDict(TypedDict, total=True, closed=True):
    """Complete camelCase governance motion dictionary."""

    motionId: str
    organizationId: str
    teamId: str
    kind: str
    state: str
    revision: MotionRevision
    leadershipRevisionAtOpen: PositiveOrganizationRevision
    leadershipRevisionAfter: PositiveOrganizationRevision | None
    incumbentParticipationId: str | None
    incumbentProfileId: str | None
    nomineeParticipationId: str | None
    nomineeProfileId: str | None
    registeredMemberCount: MotionRegisteredMemberCount
    incumbentIncluded: bool
    electorateCount: MotionElectorateCount
    requiredQuorum: MotionRequiredQuorum
    minimumYesVotes: MotionMinimumYesVotes
    openedAtMs: TimestampMs
    deadlineAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    outcome: str | None
    voidReason: str | None
    lockoutUntilMs: TimestampMs | None
    tally: OrganizationMotionTallyDict | None
    roster: list[OrganizationMotionRosterEntryDict]
    ballots: list[OrganizationMotionBallotDict]


class OrganizationMotionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase motion summary dictionary."""

    motionId: str
    kind: str
    state: str
    outcome: str | None
    voidReason: str | None
    openedAtMs: TimestampMs
    deadlineAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    lockoutUntilMs: TimestampMs | None


class OrganizationSuccessorSelectionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor selection summary dictionary."""

    selectionId: str
    round: SelectionRound
    state: str
    phase: str
    outcome: str | None
    notSelectedReason: str | None
    voidReason: str | None
    selectedParticipationId: str | None
    openedAtMs: TimestampMs
    statementsDeadlineMs: TimestampMs
    verificationDeadlineMs: TimestampMs
    closedAtMs: TimestampMs | None


class OrganizationOwnerDecisionDict(TypedDict, total=True, closed=True):
    """Complete camelCase owner decision dictionary."""

    decisionId: str
    kind: str
    state: str
    leadershipRevisionAtOpen: PositiveOrganizationRevision
    openingSelectionId: str | None
    openedAtMs: TimestampMs
    resolution: str | None
    closedAtMs: TimestampMs | None


class OrganizationSuccessorWaitingDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor waiting dictionary."""

    reason: str
    reopenAtMs: TimestampMs | None


class OrganizationSuccessorPolicyDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor qualification policy dictionary."""

    minAccepted: SuccessorPolicyThreshold
    minHighDifficultyAccepted: SuccessorPolicyThreshold
    highDifficultyStars: SuccessorPolicyThreshold
    minRatePercent: SuccessorPolicyThreshold
    maxStars: SuccessorPolicyThreshold


class OrganizationTeamGovernanceDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team governance state dictionary."""

    openMotion: OrganizationMotionSummaryDict | None
    recallLockedUntilMs: TimestampMs | None
    openSelection: OrganizationSuccessorSelectionSummaryDict | None
    ownerDecision: OrganizationOwnerDecisionDict | None
    successorStanding: str
    successorWaiting: OrganizationSuccessorWaitingDict | None
    successorPolicy: OrganizationSuccessorPolicyDict


class OrganizationGovernanceMutationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase governance command response dictionary."""

    motion: OrganizationMotionDict
    leadership: OrganizationTeamLeadershipDict
    replayed: bool


class OrganizationTeamGovernanceReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team governance read response dictionary."""

    teamId: str
    leadership: OrganizationTeamLeadershipDict
    governance: OrganizationTeamGovernanceDict
    motions: list[OrganizationMotionSummaryDict]
    selections: list[OrganizationSuccessorSelectionSummaryDict]


class OrganizationMotionReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase single motion read response dictionary."""

    motion: OrganizationMotionDict
