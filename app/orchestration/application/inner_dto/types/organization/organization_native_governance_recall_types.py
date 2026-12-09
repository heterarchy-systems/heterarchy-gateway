"""Closed wire dictionaries owned by the recall, governance actor and turn internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnReleaseCount,
    RecallFactCount,
)
from app.orchestration.schema.types.organization_types import PositiveOrganizationRevision


class OrganizationGovernanceActorDict(TypedDict, total=True, closed=True):
    """Complete camelCase governance actor dictionary."""

    participationId: str
    profileId: str


class OrganizationGovernanceNamedActorDict(TypedDict, total=True, closed=True):
    """Complete camelCase named governance actor dictionary."""

    participationId: str
    profileId: str
    displayName: str | None


class OrganizationGovernanceTurnDict(TypedDict, total=True, closed=True):
    """Complete camelCase governance turn dictionary."""

    turnId: str
    subjectKind: str
    subjectId: str
    actor: OrganizationGovernanceActorDict
    attempt: GovernanceTurnAttempt
    state: str
    engine: str | None
    model: str | None
    runId: str | None
    failureCode: str | None
    releaseCount: GovernanceTurnReleaseCount
    lastReleaseCode: str | None
    createdAtMs: TimestampMs
    finishedAtMs: TimestampMs | None


class OrganizationRecallSignalFactsDict(TypedDict, total=True, closed=True):
    """Complete camelCase POOR_MISSION_RESULT facts dictionary."""

    missionId: str
    dispositionId: str
    planId: str
    planRevision: PositiveOrganizationRevision
    acceptedStars: RecallFactCount
    totalStars: RecallFactCount
    obligations: RecallFactCount
    planStartedAtMs: TimestampMs
    decidedAtMs: TimestampMs


class OrganizationRecallSignalDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall signal dictionary."""

    signalId: str
    kind: str
    groundsKey: str
    leaderParticipationId: str
    leadershipRevision: PositiveOrganizationRevision
    facts: OrganizationRecallSignalFactsDict
    detectedAtMs: TimestampMs
    state: str
    motionId: str | None
    decisionId: str | None
    closeReason: str | None
    retryAfterMs: TimestampMs | None
    closedAtMs: TimestampMs | None


class OrganizationRecallProceedingsDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall proceedings dictionary."""

    origin: str
    signal: OrganizationRecallSignalDict | None
    ownerGrounds: str | None
    phase: str
    opinionsDeadlineMs: TimestampMs
    ballotsDeadlineMs: TimestampMs
    ballotsStartedAtMs: TimestampMs | None
    voidCause: str | None


class OrganizationRecallOpinionDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall opinion dictionary."""

    author: OrganizationGovernanceNamedActorDict
    turnId: str
    opinion: str
    recordedAtMs: TimestampMs


class OrganizationRecallBallotActDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall ballot act dictionary."""

    voter: OrganizationGovernanceNamedActorDict
    turnId: str | None
    kind: str
    reason: str | None
    invalidCode: str | None
    recordedAtMs: TimestampMs


class OrganizationRecallExclusionDict(TypedDict, total=True, closed=True):
    """Complete camelCase recall exclusion dictionary."""

    member: OrganizationGovernanceNamedActorDict
    reason: str


class OrganizationRecallReviewDict(TypedDict, total=True, closed=True):
    """Complete camelCase RECALL_REVIEW cause dictionary."""

    decisionId: str
    cause: str
    leaderParticipationId: str
    leadershipRevision: PositiveOrganizationRevision
    signal: OrganizationRecallSignalDict
    priorMotionId: str | None
    priorDecisionId: str | None
