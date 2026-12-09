"""Closed wire dictionaries owned by the Organization-level vote, selection and decision DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_governance_recall_types import (
    OrganizationGovernanceNamedActorDict,
    OrganizationGovernanceTurnDict,
    OrganizationRecallBallotActDict,
    OrganizationRecallExclusionDict,
    OrganizationRecallOpinionDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_succession_types import (
    OrganizationSuccessorStatementDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationMotionTallyDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    MotionElectorateCount,
    MotionMinimumYesVotes,
    MotionRequiredQuorum,
    MotionVoteCount,
    RecallFactCount,
    SelectionRound,
    SuccessorWorkCount,
)
from app.orchestration.schema.types.organization_orchestrator_types import OrchestratorRank
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    PositiveOrganizationRevision,
)


class OrchestratorPoorDirectResultFactsDict(TypedDict, total=True, closed=True):
    """Complete camelCase POOR_DIRECT_RESULT facts dictionary."""

    teamId: str
    teamName: str | None
    leadershipRevision: PositiveOrganizationRevision
    missionId: str
    dispositionId: str
    planId: str
    planRevision: PositiveOrganizationRevision
    acceptedStars: RecallFactCount
    totalStars: RecallFactCount
    obligations: RecallFactCount
    planStartedAtMs: TimestampMs
    decidedAtMs: TimestampMs


class OrchestratorVerifierMistakeDict(TypedDict, total=True, closed=True):
    """Complete camelCase verifier mistake dictionary."""

    selectionId: str
    teamId: str
    leader: OrganizationGovernanceNamedActorDict
    selectionOpenedAtMs: TimestampMs
    fact: str
    factId: str
    factAtMs: TimestampMs


class OrchestratorVerifierStandingLostFactsDict(TypedDict, total=True, closed=True):
    """Complete camelCase VERIFIER_STANDING_LOST facts dictionary."""

    baselineMs: TimestampMs
    mistakes: list[OrchestratorVerifierMistakeDict]


type OrchestratorSignalFactsDict = (
    OrchestratorPoorDirectResultFactsDict | OrchestratorVerifierStandingLostFactsDict
)


class OrchestratorSignalDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator signal dictionary."""

    signalId: str
    kind: str
    groundsKey: str
    seatRevision: PositiveOrganizationRevision
    orchestratorParticipationId: str
    facts: OrchestratorSignalFactsDict
    detectedAtMs: TimestampMs
    state: str
    motionId: str | None
    decisionId: str | None
    closeReason: str | None
    retryAfterMs: TimestampMs | None
    closedAtMs: TimestampMs | None


class OrchestratorElectorDict(TypedDict, total=True, closed=True):
    """Complete camelCase elector dictionary."""

    elector: OrganizationGovernanceNamedActorDict
    teamId: str
    teamName: str | None
    leadershipRevisionAtOpen: PositiveOrganizationRevision
    standing: str
    stillLeader: bool


class OrchestratorProceedingsDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator vote proceedings dictionary."""

    origin: str
    signal: OrchestratorSignalDict | None
    ownerGrounds: str | None
    phase: str
    opinionsDeadlineMs: TimestampMs
    ballotsDeadlineMs: TimestampMs
    ballotsStartedAtMs: TimestampMs | None
    voidCause: str | None


class OrchestratorMotionDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator vote dictionary."""

    motionId: str
    organizationId: str
    seatRevision: PositiveOrganizationRevision
    subject: OrganizationGovernanceNamedActorDict
    state: str
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    electorateCount: MotionElectorateCount
    requiredQuorum: MotionRequiredQuorum
    minimumYes: MotionMinimumYesVotes
    outcome: str | None
    voidReason: str | None
    tally: OrganizationMotionTallyDict | None
    invalidCount: MotionVoteCount
    electorate: list[OrchestratorElectorDict]
    proceedings: OrchestratorProceedingsDict
    opinions: list[OrganizationRecallOpinionDict]
    ballotActs: list[OrganizationRecallBallotActDict]
    exclusions: list[OrganizationRecallExclusionDict]
    turns: list[OrganizationGovernanceTurnDict]


class OrchestratorMotionReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator vote read response dictionary."""

    motion: OrchestratorMotionDict


class OrchestratorSelectionMemberDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator selection member dictionary."""

    leader: OrganizationGovernanceNamedActorDict
    teamId: str
    teamName: str
    leadershipRevisionAtOpen: PositiveOrganizationRevision
    joinedAtMs: TimestampMs
    acceptedCount: SuccessorWorkCount
    highDifficultyAcceptedCount: SuccessorWorkCount
    acceptedWeight: SuccessorWorkCount
    assignedWeight: SuccessorWorkCount
    disqualifiedReason: str | None
    eligibility: str
    fixedRole: str | None
    candidacy: str | None
    verifierPool: str | None
    mayVerify: bool | None
    result: str | None
    rank: OrchestratorRank | None
    tied: bool
    selected: bool


class OrchestratorSelectionDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator selection dictionary."""

    selectionId: str
    organizationId: str
    replacementId: str
    seatRevision: PositiveOrganizationRevision
    round: SelectionRound
    state: str
    phase: str
    verifier: OrganizationGovernanceNamedActorDict | None
    openedAtMs: TimestampMs
    statementsDeadlineMs: TimestampMs
    verificationDeadlineMs: TimestampMs
    verificationStartedAtMs: TimestampMs | None
    closedAtMs: TimestampMs | None
    outcome: str | None
    notSelectedReason: str | None
    voidReason: str | None
    selected: OrganizationGovernanceNamedActorDict | None
    countsAsFailedRound: bool | None
    members: list[OrchestratorSelectionMemberDict]
    statements: list[OrganizationSuccessorStatementDict]
    turns: list[OrganizationGovernanceTurnDict]


class OrchestratorSelectionReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator selection read response dictionary."""

    selection: OrchestratorSelectionDict


class OrchestratorReviewDict(TypedDict, total=True, closed=True):
    """Complete camelCase ORCHESTRATOR_REVIEW detail dictionary."""

    signal: OrchestratorSignalDict | None
    ownerGrounds: str | None
    priorMotion: OrchestratorMotionDict | None
    priorDecisionId: str | None


class OrchestratorAppointmentCandidateDict(TypedDict, total=True, closed=True):
    """Complete camelCase appointment candidate dictionary."""

    member: OrchestratorSelectionMemberDict
    statement: OrganizationSuccessorStatementDict


class OrchestratorAppointmentDict(TypedDict, total=True, closed=True):
    """Complete camelCase ORCHESTRATOR_APPOINTMENT detail dictionary."""

    selectionId: str
    candidates: list[OrchestratorAppointmentCandidateDict]


class OrchestratorStalledDict(TypedDict, total=True, closed=True):
    """Complete camelCase ORCHESTRATOR_SELECTION_STALLED detail dictionary."""

    failedRounds: NonNegativeOrganizationCount
    lastSelectionId: str | None


class OrchestratorDecisionDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level owner decision dictionary."""

    decisionId: str
    kind: str
    cause: str
    state: str
    seatRevision: PositiveOrganizationRevision
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    resolution: str | None
    appointed: OrganizationGovernanceNamedActorDict | None
    countsAsRetention: bool | None
    allowedResolutions: list[str]
    review: OrchestratorReviewDict | None
    appointment: OrchestratorAppointmentDict | None
    stalled: OrchestratorStalledDict | None


class OrchestratorDecisionResolveResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level owner decision resolve response dictionary."""

    decision: OrchestratorDecisionDict
    replayed: bool
