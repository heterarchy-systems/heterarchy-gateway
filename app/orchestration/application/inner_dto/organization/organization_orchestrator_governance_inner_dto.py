"""Immutable DTOs for the Organization-level governance read and commands."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationSuccessorPolicyDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceActorDto,
    OrganizationGovernanceNamedActorDto,
    optional_label,
    optional_uuid,
)
from app.orchestration.application.inner_dto.organization.organization_orchestrator_record_inner_dto import (
    OrchestratorDecisionDto,
    OrchestratorMotionDto,
    OrchestratorSelectionDto,
    OrchestratorSignalDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_governance_types import (
    OrchestratorAdvanceDict,
    OrchestratorAdvanceResponseDict,
    OrchestratorDecidedDict,
    OrchestratorDecisionResolveRequestDict,
    OrchestratorDecisionSummaryDict,
    OrchestratorGovernanceReadResponseDict,
    OrchestratorHistoryDict,
    OrchestratorLeaderDict,
    OrchestratorMotionSummaryDict,
    OrchestratorOpenedDict,
    OrchestratorPolicyDict,
    OrchestratorRecallOpenRequestDict,
    OrchestratorRecallOpenResponseDict,
    OrchestratorReplacementCloserDict,
    OrchestratorReplacementDict,
    OrchestratorRetentionDict,
    OrchestratorSeatDict,
    OrchestratorSeatedDict,
    OrchestratorSeatHistoryDict,
    OrchestratorSelectionSummaryDict,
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
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationOwnerDecisionStateEnum,
    OrganizationRecallOriginEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
)
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorCandidateBlockEnum,
    OrganizationOrchestratorDecidedKindEnum,
    OrganizationOrchestratorDecidedOutcomeEnum,
    OrganizationOrchestratorDecisionCauseEnum,
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorDisqualifiedReasonEnum,
    OrganizationOrchestratorLeaderStandingEnum,
    OrganizationOrchestratorMotionOutcomeEnum,
    OrganizationOrchestratorNotSelectedReasonEnum,
    OrganizationOrchestratorOpenedKindEnum,
    OrganizationOrchestratorRecallOpenedKindEnum,
    OrganizationOrchestratorReplacementCauseEnum,
    OrganizationOrchestratorReplacementCloserEnum,
    OrganizationOrchestratorReplacementStateEnum,
    OrganizationOrchestratorResolutionEnum,
    OrganizationOrchestratorRetentionSourceEnum,
    OrganizationOrchestratorSeatBasisEnum,
    OrganizationOrchestratorSeatStandingEnum,
    OrganizationOrchestratorVoidReasonEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorRecallOpenCommandDto:
    """Immutable owner request to replace the Orchestrator."""

    request_id: UUID
    expected_seat_revision: PositiveOrganizationRevision
    grounds: str | None

    def to_dict(self) -> OrchestratorRecallOpenRequestDict:
        """Serialize the command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator recall open request dictionary.
        """
        result = OrchestratorRecallOpenRequestDict(
            requestId=str(self.request_id),
            expectedSeatRevision=self.expected_seat_revision,
            grounds=self.grounds,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorDecisionResolveCommandDto:
    """Immutable owner answer to an Organization-level decision."""

    request_id: UUID
    resolution: OrganizationOrchestratorResolutionEnum
    participation_id: UUID | None

    def to_dict(self) -> OrchestratorDecisionResolveRequestDict:
        """Serialize the command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision resolve request dictionary.
        """
        result = OrchestratorDecisionResolveRequestDict(
            requestId=str(self.request_id),
            resolution=self.resolution.value,
            participationId=optional_uuid(value=self.participation_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorRetentionDto:
    """Immutable retention of the current Orchestrator."""

    source: OrganizationOrchestratorRetentionSourceEnum
    id: UUID
    at_ms: TimestampMs

    def to_dict(self) -> OrchestratorRetentionDict:
        """Serialize the retention using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase retention dictionary.
        """
        result = OrchestratorRetentionDict(
            source=self.source.value,
            id=str(self.id),
            atMs=self.at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSeatDto:
    """Immutable seated Orchestrator."""

    actor: OrganizationGovernanceNamedActorDto
    seat_revision: PositiveOrganizationRevision
    seated_at_ms: TimestampMs
    standing: OrganizationOrchestratorSeatStandingEnum
    retention: OrchestratorRetentionDto | None
    verifier_mistakes: NonNegativeOrganizationCount
    verifier_baseline_ms: TimestampMs

    def to_dict(self) -> OrchestratorSeatDict:
        """Serialize the seat using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator seat dictionary.
        """
        result = OrchestratorSeatDict(
            actor=self.actor.to_dict(),
            seatRevision=self.seat_revision,
            seatedAtMs=self.seated_at_ms,
            standing=self.standing.value,
            retention=self.retention.to_dict() if self.retention is not None else None,
            verifierMistakes=self.verifier_mistakes,
            verifierBaselineMs=self.verifier_baseline_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorPolicyDto:
    """Immutable Organization-level policy."""

    leader_count: NonNegativeOrganizationCount
    counted_leader_count: NonNegativeOrganizationCount
    vote_possible: bool
    required_quorum: MotionRequiredQuorum | None
    minimum_yes: MotionMinimumYesVotes | None
    opinions_window_ms: NonNegativeInt64
    ballots_window_ms: NonNegativeInt64
    verifier_mistakes_before_replacement: NonNegativeOrganizationCount
    failed_rounds_before_owner: NonNegativeOrganizationCount
    successor_policy: OrganizationSuccessorPolicyDto

    def to_dict(self) -> OrchestratorPolicyDict:
        """Serialize the policy using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level policy dictionary.
        """
        result = OrchestratorPolicyDict(
            leaderCount=self.leader_count,
            countedLeaderCount=self.counted_leader_count,
            votePossible=self.vote_possible,
            requiredQuorum=self.required_quorum,
            minimumYes=self.minimum_yes,
            opinionsWindowMs=self.opinions_window_ms,
            ballotsWindowMs=self.ballots_window_ms,
            verifierMistakesBeforeReplacement=self.verifier_mistakes_before_replacement,
            failedRoundsBeforeOwner=self.failed_rounds_before_owner,
            successorPolicy=self.successor_policy.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorLeaderDto:
    """Immutable ACTIVE Team Leader."""

    team_id: UUID
    team_name: str
    leader: OrganizationGovernanceNamedActorDto
    leadership_revision: PositiveOrganizationRevision
    standing: OrganizationOrchestratorLeaderStandingEnum
    candidate_block: OrganizationOrchestratorCandidateBlockEnum | None
    disqualified_reason: OrganizationOrchestratorDisqualifiedReasonEnum | None

    def to_dict(self) -> OrchestratorLeaderDict:
        """Serialize the leader using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team Leader dictionary.
        """
        result = OrchestratorLeaderDict(
            teamId=str(self.team_id),
            teamName=self.team_name,
            leader=self.leader.to_dict(),
            leadershipRevision=self.leadership_revision,
            standing=self.standing.value,
            candidateBlock=optional_label(value=self.candidate_block),
            disqualifiedReason=optional_label(value=self.disqualified_reason),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorReplacementCloserDto:
    """Immutable record that closed a replacement."""

    kind: OrganizationOrchestratorReplacementCloserEnum
    id: UUID

    def to_dict(self) -> OrchestratorReplacementCloserDict:
        """Serialize the closer using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase replacement closer dictionary.
        """
        result = OrchestratorReplacementCloserDict(kind=self.kind.value, id=str(self.id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorReplacementDto:
    """Immutable replacement row of the current seat."""

    replacement_id: UUID
    seat_revision: PositiveOrganizationRevision
    state: OrganizationOrchestratorReplacementStateEnum
    cause_kind: OrganizationOrchestratorReplacementCauseEnum
    cause_id: UUID
    failed_rounds: NonNegativeOrganizationCount
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    closed_by: OrchestratorReplacementCloserDto | None

    def to_dict(self) -> OrchestratorReplacementDict:
        """Serialize the replacement using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase replacement dictionary.
        """
        result = OrchestratorReplacementDict(
            replacementId=str(self.replacement_id),
            seatRevision=self.seat_revision,
            state=self.state.value,
            causeKind=self.cause_kind.value,
            causeId=str(self.cause_id),
            failedRounds=self.failed_rounds,
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
            closedBy=self.closed_by.to_dict() if self.closed_by is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSeatHistoryDto:
    """Immutable ended Orchestrator seat."""

    seat_revision: PositiveOrganizationRevision
    actor: OrganizationGovernanceNamedActorDto
    seated_at_ms: TimestampMs
    ended_at_ms: TimestampMs
    basis: OrganizationOrchestratorSeatBasisEnum
    basis_ref: UUID | None

    def to_dict(self) -> OrchestratorSeatHistoryDict:
        """Serialize the ended seat using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ended seat dictionary.
        """
        result = OrchestratorSeatHistoryDict(
            seatRevision=self.seat_revision,
            actor=self.actor.to_dict(),
            seatedAtMs=self.seated_at_ms,
            endedAtMs=self.ended_at_ms,
            basis=self.basis.value,
            basisRef=optional_uuid(value=self.basis_ref),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorMotionSummaryDto:
    """Immutable Orchestrator vote summary."""

    motion_id: UUID
    seat_revision: PositiveOrganizationRevision
    origin: OrganizationRecallOriginEnum
    outcome: OrganizationOrchestratorMotionOutcomeEnum | None
    void_reason: OrganizationOrchestratorVoidReasonEnum | None
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrchestratorMotionSummaryDict:
        """Serialize the vote summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator vote summary dictionary.
        """
        result = OrchestratorMotionSummaryDict(
            motionId=str(self.motion_id),
            seatRevision=self.seat_revision,
            origin=self.origin.value,
            outcome=optional_label(value=self.outcome),
            voidReason=optional_label(value=self.void_reason),
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSelectionSummaryDto:
    """Immutable Orchestrator selection summary."""

    selection_id: UUID
    replacement_id: UUID
    seat_revision: PositiveOrganizationRevision
    round: SelectionRound
    outcome: OrganizationSuccessorSelectionOutcomeEnum | None
    not_selected_reason: OrganizationOrchestratorNotSelectedReasonEnum | None
    void_reason: OrganizationOrchestratorVoidReasonEnum | None
    selected_participation_id: UUID | None
    counts_as_failed_round: bool | None
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrchestratorSelectionSummaryDict:
        """Serialize the selection summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator selection summary dictionary.
        """
        result = OrchestratorSelectionSummaryDict(
            selectionId=str(self.selection_id),
            replacementId=str(self.replacement_id),
            seatRevision=self.seat_revision,
            round=self.round,
            outcome=optional_label(value=self.outcome),
            notSelectedReason=optional_label(value=self.not_selected_reason),
            voidReason=optional_label(value=self.void_reason),
            selectedParticipationId=optional_uuid(value=self.selected_participation_id),
            countsAsFailedRound=self.counts_as_failed_round,
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorDecisionSummaryDto:
    """Immutable Organization-level owner decision summary."""

    decision_id: UUID
    kind: OrganizationOrchestratorDecisionKindEnum
    cause: OrganizationOrchestratorDecisionCauseEnum
    state: OrganizationOwnerDecisionStateEnum
    resolution: OrganizationOrchestratorResolutionEnum | None
    counts_as_retention: bool | None
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrchestratorDecisionSummaryDict:
        """Serialize the decision summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision summary dictionary.
        """
        result = OrchestratorDecisionSummaryDict(
            decisionId=str(self.decision_id),
            kind=self.kind.value,
            cause=self.cause.value,
            state=self.state.value,
            resolution=optional_label(value=self.resolution),
            countsAsRetention=self.counts_as_retention,
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorHistoryDto:
    """Immutable newest-first Organization-level governance history."""

    seats: tuple[OrchestratorSeatHistoryDto, ...]
    motions: tuple[OrchestratorMotionSummaryDto, ...]
    selections: tuple[OrchestratorSelectionSummaryDto, ...]
    decisions: tuple[OrchestratorDecisionSummaryDto, ...]

    def to_dict(self) -> OrchestratorHistoryDict:
        """Serialize the history using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level governance history dictionary.
        """
        result = OrchestratorHistoryDict(
            seats=[item.to_dict() for item in self.seats],
            motions=[item.to_dict() for item in self.motions],
            selections=[item.to_dict() for item in self.selections],
            decisions=[item.to_dict() for item in self.decisions],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorGovernanceReadResponseDto:
    """Immutable Organization-level governance read."""

    organization_id: UUID
    orchestrator: OrchestratorSeatDto
    policy: OrchestratorPolicyDto
    leaders: tuple[OrchestratorLeaderDto, ...]
    pending_signals: tuple[OrchestratorSignalDto, ...]
    replacement: OrchestratorReplacementDto | None
    motion: OrchestratorMotionDto | None
    selection: OrchestratorSelectionDto | None
    owner_decision: OrchestratorDecisionDto | None
    history: OrchestratorHistoryDto

    def to_dict(self) -> OrchestratorGovernanceReadResponseDict:
        """Serialize the governance read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level governance read dictionary.
        """
        result = OrchestratorGovernanceReadResponseDict(
            organizationId=str(self.organization_id),
            orchestrator=self.orchestrator.to_dict(),
            policy=self.policy.to_dict(),
            leaders=[item.to_dict() for item in self.leaders],
            pendingSignals=[item.to_dict() for item in self.pending_signals],
            replacement=self.replacement.to_dict() if self.replacement is not None else None,
            motion=self.motion.to_dict() if self.motion is not None else None,
            selection=self.selection.to_dict() if self.selection is not None else None,
            ownerDecision=self.owner_decision.to_dict()
            if self.owner_decision is not None
            else None,
            history=self.history.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorOpenedDto:
    """Immutable subject an advance or an owner request opened."""

    kind: OrganizationOrchestratorOpenedKindEnum | OrganizationOrchestratorRecallOpenedKindEnum
    id: UUID

    def to_dict(self) -> OrchestratorOpenedDict:
        """Serialize the opened subject using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase opened subject dictionary.
        """
        result = OrchestratorOpenedDict(kind=self.kind.value, id=str(self.id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorDecidedDto:
    """Immutable subject an advance decided."""

    kind: OrganizationOrchestratorDecidedKindEnum
    id: UUID
    outcome: OrganizationOrchestratorDecidedOutcomeEnum

    def to_dict(self) -> OrchestratorDecidedDict:
        """Serialize the decided subject using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase decided subject dictionary.
        """
        result = OrchestratorDecidedDict(
            kind=self.kind.value,
            id=str(self.id),
            outcome=self.outcome.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSeatedDto:
    """Immutable Orchestrator an advance seated."""

    seat_revision: PositiveOrganizationRevision
    actor: OrganizationGovernanceActorDto

    def to_dict(self) -> OrchestratorSeatedDict:
        """Serialize the seated Orchestrator using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase seated Orchestrator dictionary.
        """
        result = OrchestratorSeatedDict(
            seatRevision=self.seat_revision,
            actor=self.actor.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorAdvanceDto:
    """Immutable result of one Organization-level advance."""

    request_id: UUID
    opened: OrchestratorOpenedDto | None
    launched_turn_ids: tuple[UUID, ...]
    skipped_turn_ids: tuple[UUID, ...]
    decided: OrchestratorDecidedDto | None
    seated: OrchestratorSeatedDto | None

    def to_dict(self) -> OrchestratorAdvanceDict:
        """Serialize the advance result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level advance dictionary.
        """
        result = OrchestratorAdvanceDict(
            requestId=str(self.request_id),
            opened=self.opened.to_dict() if self.opened is not None else None,
            launchedTurnIds=[str(item) for item in self.launched_turn_ids],
            skippedTurnIds=[str(item) for item in self.skipped_turn_ids],
            decided=self.decided.to_dict() if self.decided is not None else None,
            seated=self.seated.to_dict() if self.seated is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorAdvanceResponseDto:
    """Immutable Organization-level advance response."""

    advance: OrchestratorAdvanceDto
    governance: OrchestratorGovernanceReadResponseDto

    def to_dict(self) -> OrchestratorAdvanceResponseDict:
        """Serialize the advance response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level advance response dictionary.
        """
        result = OrchestratorAdvanceResponseDict(
            advance=self.advance.to_dict(),
            governance=self.governance.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorRecallOpenResponseDto:
    """Immutable owner request result with the governance read after it."""

    opened: OrchestratorOpenedDto
    governance: OrchestratorGovernanceReadResponseDto
    replayed: bool

    def to_dict(self) -> OrchestratorRecallOpenResponseDict:
        """Serialize the recall open response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator recall open response dictionary.
        """
        result = OrchestratorRecallOpenResponseDict(
            opened=self.opened.to_dict(),
            governance=self.governance.to_dict(),
            replayed=self.replayed,
        )
        return result
