"""Closed wire dictionaries owned by the successor selection internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationOwnerDecisionDict,
    OrganizationTeamGovernanceReadResponseDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnReleaseCount,
    SelectionRound,
    SuccessorWorkCount,
)
from app.orchestration.schema.types.organization_types import PositiveOrganizationRevision


class OrganizationGovernanceActorDict(TypedDict, total=True, closed=True):
    """Complete camelCase governance actor dictionary."""

    participationId: str
    profileId: str


class OrganizationSuccessorSelectionMemberDict(TypedDict, total=True, closed=True):
    """Complete camelCase selection member snapshot dictionary."""

    participationId: str
    profileId: str
    joinedAtMs: TimestampMs
    acceptedCount: SuccessorWorkCount
    highDifficultyAcceptedCount: SuccessorWorkCount
    acceptedWeight: SuccessorWorkCount
    assignedWeight: SuccessorWorkCount
    disqualifiedReason: str | None
    standing: str | None
    tied: bool
    selected: bool


class OrganizationSuccessorStatementSectionsDict(TypedDict, total=True, closed=True):
    """Complete camelCase statement sections dictionary."""

    goal: str
    plan: str
    risks: str
    handover: str
    citations: list[str]


class OrganizationSuccessorJudgmentDict(TypedDict, total=True, closed=True):
    """Complete camelCase criterion judgment dictionary."""

    criterion: str
    judgment: str
    evidence: str | None


class OrganizationSuccessorStatementDict(TypedDict, total=True, closed=True):
    """Complete camelCase candidate statement dictionary."""

    turnId: str
    candidate: OrganizationGovernanceActorDict
    state: str
    invalidReason: str | None
    declineReason: str | None
    sections: OrganizationSuccessorStatementSectionsDict | None
    recordedAtMs: TimestampMs
    judgments: list[OrganizationSuccessorJudgmentDict]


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


class OrganizationSuccessorSelectionDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor selection dictionary."""

    selectionId: str
    organizationId: str
    teamId: str
    round: SelectionRound
    state: str
    phase: str
    leadershipRevisionAtOpen: PositiveOrganizationRevision
    leadershipRevisionAfter: PositiveOrganizationRevision | None
    excluded: OrganizationGovernanceActorDict | None
    verifier: OrganizationGovernanceActorDict
    openedAtMs: TimestampMs
    statementsDeadlineMs: TimestampMs
    verificationDeadlineMs: TimestampMs
    verificationStartedAtMs: TimestampMs | None
    closedAtMs: TimestampMs | None
    outcome: str | None
    notSelectedReason: str | None
    voidReason: str | None
    selected: OrganizationGovernanceActorDict | None
    members: list[OrganizationSuccessorSelectionMemberDict]
    statements: list[OrganizationSuccessorStatementDict]
    turns: list[OrganizationGovernanceTurnDict]


class OrganizationSuccessorSelectionReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase successor selection read response dictionary."""

    selection: OrganizationSuccessorSelectionDict


class OrganizationSuccessorAdvanceDict(TypedDict, total=True, closed=True):
    """Complete camelCase advance result dictionary."""

    requestId: str
    openedSelectionId: str | None
    launchedTurnIds: list[str]
    skippedTurnIds: list[str]
    decidedOutcome: str | None


class OrganizationSuccessorAdvanceResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase advance response dictionary."""

    advance: OrganizationSuccessorAdvanceDict
    governance: OrganizationTeamGovernanceReadResponseDict


class OrganizationOwnerDecisionResolveResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase owner decision resolve response dictionary."""

    decision: OrganizationOwnerDecisionDict
    replayed: bool
