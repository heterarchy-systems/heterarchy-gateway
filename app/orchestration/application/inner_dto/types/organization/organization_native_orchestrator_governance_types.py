"""Closed wire dictionaries owned by the Organization-level governance read and command DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_governance_recall_types import (
    OrganizationGovernanceActorDict,
    OrganizationGovernanceNamedActorDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationSuccessorPolicyDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_record_types import (
    OrchestratorDecisionDict,
    OrchestratorMotionDict,
    OrchestratorSelectionDict,
    OrchestratorSignalDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    MotionMinimumYesVotes,
    MotionRequiredQuorum,
    SelectionRound,
)
from app.orchestration.schema.types.organization_types import (
    NonNegativeInt64,
    NonNegativeOrganizationCount,
    PositiveOrganizationRevision,
)


class OrchestratorRecallOpenRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator recall open request dictionary."""

    requestId: str
    expectedSeatRevision: PositiveOrganizationRevision
    grounds: str | None


class OrchestratorDecisionResolveRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level owner decision resolve request dictionary."""

    requestId: str
    resolution: str
    participationId: str | None


class OrchestratorRetentionDict(TypedDict, total=True, closed=True):
    """Complete camelCase retention dictionary."""

    source: str
    id: str
    atMs: TimestampMs


class OrchestratorSeatDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator seat dictionary."""

    actor: OrganizationGovernanceNamedActorDict
    seatRevision: PositiveOrganizationRevision
    seatedAtMs: TimestampMs
    standing: str
    retention: OrchestratorRetentionDict | None
    verifierMistakes: NonNegativeOrganizationCount
    verifierBaselineMs: TimestampMs


class OrchestratorPolicyDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level policy dictionary."""

    leaderCount: NonNegativeOrganizationCount
    countedLeaderCount: NonNegativeOrganizationCount
    votePossible: bool
    requiredQuorum: MotionRequiredQuorum | None
    minimumYes: MotionMinimumYesVotes | None
    opinionsWindowMs: NonNegativeInt64
    ballotsWindowMs: NonNegativeInt64
    verifierMistakesBeforeReplacement: NonNegativeOrganizationCount
    failedRoundsBeforeOwner: NonNegativeOrganizationCount
    successorPolicy: OrganizationSuccessorPolicyDict


class OrchestratorLeaderDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team Leader dictionary."""

    teamId: str
    teamName: str
    leader: OrganizationGovernanceNamedActorDict
    leadershipRevision: PositiveOrganizationRevision
    standing: str
    candidateBlock: str | None
    disqualifiedReason: str | None


class OrchestratorReplacementCloserDict(TypedDict, total=True, closed=True):
    """Complete camelCase replacement closer dictionary."""

    kind: str
    id: str


class OrchestratorReplacementDict(TypedDict, total=True, closed=True):
    """Complete camelCase replacement dictionary."""

    replacementId: str
    seatRevision: PositiveOrganizationRevision
    state: str
    causeKind: str
    causeId: str
    failedRounds: NonNegativeOrganizationCount
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None
    closedBy: OrchestratorReplacementCloserDict | None


class OrchestratorSeatHistoryDict(TypedDict, total=True, closed=True):
    """Complete camelCase ended seat dictionary."""

    seatRevision: PositiveOrganizationRevision
    actor: OrganizationGovernanceNamedActorDict
    seatedAtMs: TimestampMs
    endedAtMs: TimestampMs
    basis: str
    basisRef: str | None


class OrchestratorMotionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator vote summary dictionary."""

    motionId: str
    seatRevision: PositiveOrganizationRevision
    origin: str
    outcome: str | None
    voidReason: str | None
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None


class OrchestratorSelectionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator selection summary dictionary."""

    selectionId: str
    replacementId: str
    seatRevision: PositiveOrganizationRevision
    round: SelectionRound
    outcome: str | None
    notSelectedReason: str | None
    voidReason: str | None
    selectedParticipationId: str | None
    countsAsFailedRound: bool | None
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None


class OrchestratorDecisionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level owner decision summary dictionary."""

    decisionId: str
    kind: str
    cause: str
    state: str
    resolution: str | None
    countsAsRetention: bool | None
    openedAtMs: TimestampMs
    closedAtMs: TimestampMs | None


class OrchestratorHistoryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level governance history dictionary."""

    seats: list[OrchestratorSeatHistoryDict]
    motions: list[OrchestratorMotionSummaryDict]
    selections: list[OrchestratorSelectionSummaryDict]
    decisions: list[OrchestratorDecisionSummaryDict]


class OrchestratorGovernanceReadResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level governance read dictionary."""

    organizationId: str
    orchestrator: OrchestratorSeatDict
    policy: OrchestratorPolicyDict
    leaders: list[OrchestratorLeaderDict]
    pendingSignals: list[OrchestratorSignalDict]
    replacement: OrchestratorReplacementDict | None
    motion: OrchestratorMotionDict | None
    selection: OrchestratorSelectionDict | None
    ownerDecision: OrchestratorDecisionDict | None
    history: OrchestratorHistoryDict


class OrchestratorOpenedDict(TypedDict, total=True, closed=True):
    """Complete camelCase opened subject dictionary."""

    kind: str
    id: str


class OrchestratorDecidedDict(TypedDict, total=True, closed=True):
    """Complete camelCase decided subject dictionary."""

    kind: str
    id: str
    outcome: str


class OrchestratorSeatedDict(TypedDict, total=True, closed=True):
    """Complete camelCase seated Orchestrator dictionary."""

    seatRevision: PositiveOrganizationRevision
    actor: OrganizationGovernanceActorDict


class OrchestratorAdvanceDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level advance dictionary."""

    requestId: str
    opened: OrchestratorOpenedDict | None
    launchedTurnIds: list[str]
    skippedTurnIds: list[str]
    decided: OrchestratorDecidedDict | None
    seated: OrchestratorSeatedDict | None


class OrchestratorAdvanceResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization-level advance response dictionary."""

    advance: OrchestratorAdvanceDict
    governance: OrchestratorGovernanceReadResponseDict


class OrchestratorRecallOpenResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Orchestrator recall open response dictionary."""

    opened: OrchestratorOpenedDict
    governance: OrchestratorGovernanceReadResponseDict
    replayed: bool
