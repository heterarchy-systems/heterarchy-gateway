"""Immutable DTOs for the Organization-level vote, selection rounds and owner decisions."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationMotionTallyDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceNamedActorDto,
    OrganizationGovernanceTurnDto,
    OrganizationRecallBallotActDto,
    OrganizationRecallExclusionDto,
    OrganizationRecallOpinionDto,
    optional_label,
    optional_uuid,
)
from app.orchestration.application.inner_dto.organization.organization_governance_succession_inner_dto import (
    OrganizationSuccessorStatementDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_record_types import (
    OrchestratorAppointmentCandidateDict,
    OrchestratorAppointmentDict,
    OrchestratorDecisionDict,
    OrchestratorDecisionResolveResponseDict,
    OrchestratorElectorDict,
    OrchestratorMotionDict,
    OrchestratorMotionReadResponseDict,
    OrchestratorPoorDirectResultFactsDict,
    OrchestratorProceedingsDict,
    OrchestratorReviewDict,
    OrchestratorSelectionDict,
    OrchestratorSelectionMemberDict,
    OrchestratorSelectionReadResponseDict,
    OrchestratorSignalDict,
    OrchestratorStalledDict,
    OrchestratorVerifierMistakeDict,
    OrchestratorVerifierStandingLostFactsDict,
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
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationMotionStateEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationRecallOriginEnum,
    OrganizationRecallPhaseEnum,
    OrganizationRecallSignalStateEnum,
    OrganizationRecallVoidCauseEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
    OrganizationSuccessorSelectionPhaseEnum,
    OrganizationSuccessorSelectionStateEnum,
)
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorCandidacyEnum,
    OrganizationOrchestratorDecisionCauseEnum,
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorDisqualifiedReasonEnum,
    OrganizationOrchestratorFixedRoleEnum,
    OrganizationOrchestratorLeaderStandingEnum,
    OrganizationOrchestratorMemberEligibilityEnum,
    OrganizationOrchestratorMemberResultEnum,
    OrganizationOrchestratorMistakeFactEnum,
    OrganizationOrchestratorMotionOutcomeEnum,
    OrganizationOrchestratorNotSelectedReasonEnum,
    OrganizationOrchestratorResolutionEnum,
    OrganizationOrchestratorSignalCloseReasonEnum,
    OrganizationOrchestratorSignalKindEnum,
    OrganizationOrchestratorVerifierPoolEnum,
    OrganizationOrchestratorVoidReasonEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorPoorDirectResultFactsDto:
    """Immutable POOR_DIRECT_RESULT facts."""

    team_id: UUID
    team_name: str | None
    leadership_revision: PositiveOrganizationRevision
    mission_id: UUID
    disposition_id: UUID
    plan_id: UUID
    plan_revision: PositiveOrganizationRevision
    accepted_stars: RecallFactCount
    total_stars: RecallFactCount
    obligations: RecallFactCount
    plan_started_at_ms: TimestampMs
    decided_at_ms: TimestampMs

    def to_dict(self) -> OrchestratorPoorDirectResultFactsDict:
        """Serialize the facts using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase POOR_DIRECT_RESULT facts dictionary.
        """
        result = OrchestratorPoorDirectResultFactsDict(
            teamId=str(self.team_id),
            teamName=self.team_name,
            leadershipRevision=self.leadership_revision,
            missionId=str(self.mission_id),
            dispositionId=str(self.disposition_id),
            planId=str(self.plan_id),
            planRevision=self.plan_revision,
            acceptedStars=self.accepted_stars,
            totalStars=self.total_stars,
            obligations=self.obligations,
            planStartedAtMs=self.plan_started_at_ms,
            decidedAtMs=self.decided_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorVerifierMistakeDto:
    """Immutable verifier mistake."""

    selection_id: UUID
    team_id: UUID
    leader: OrganizationGovernanceNamedActorDto
    selection_opened_at_ms: TimestampMs
    fact: OrganizationOrchestratorMistakeFactEnum
    fact_id: UUID
    fact_at_ms: TimestampMs

    def to_dict(self) -> OrchestratorVerifierMistakeDict:
        """Serialize the mistake using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase verifier mistake dictionary.
        """
        result = OrchestratorVerifierMistakeDict(
            selectionId=str(self.selection_id),
            teamId=str(self.team_id),
            leader=self.leader.to_dict(),
            selectionOpenedAtMs=self.selection_opened_at_ms,
            fact=self.fact.value,
            factId=str(self.fact_id),
            factAtMs=self.fact_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorVerifierStandingLostFactsDto:
    """Immutable VERIFIER_STANDING_LOST facts."""

    baseline_ms: TimestampMs
    mistakes: tuple[OrchestratorVerifierMistakeDto, ...]

    def to_dict(self) -> OrchestratorVerifierStandingLostFactsDict:
        """Serialize the facts using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase VERIFIER_STANDING_LOST facts dictionary.
        """
        result = OrchestratorVerifierStandingLostFactsDict(
            baselineMs=self.baseline_ms,
            mistakes=[item.to_dict() for item in self.mistakes],
        )
        return result


type OrchestratorSignalFactsDto = (
    OrchestratorPoorDirectResultFactsDto | OrchestratorVerifierStandingLostFactsDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSignalDto:
    """Immutable Orchestrator signal."""

    signal_id: UUID
    kind: OrganizationOrchestratorSignalKindEnum
    grounds_key: UUID
    seat_revision: PositiveOrganizationRevision
    orchestrator_participation_id: UUID
    facts: OrchestratorSignalFactsDto
    detected_at_ms: TimestampMs
    state: OrganizationRecallSignalStateEnum
    motion_id: UUID | None
    decision_id: UUID | None
    close_reason: OrganizationOrchestratorSignalCloseReasonEnum | None
    retry_after_ms: TimestampMs | None
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrchestratorSignalDict:
        """Serialize the signal using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator signal dictionary.
        """
        result = OrchestratorSignalDict(
            signalId=str(self.signal_id),
            kind=self.kind.value,
            groundsKey=str(self.grounds_key),
            seatRevision=self.seat_revision,
            orchestratorParticipationId=str(self.orchestrator_participation_id),
            facts=self.facts.to_dict(),
            detectedAtMs=self.detected_at_ms,
            state=self.state.value,
            motionId=optional_uuid(value=self.motion_id),
            decisionId=optional_uuid(value=self.decision_id),
            closeReason=optional_label(value=self.close_reason),
            retryAfterMs=self.retry_after_ms,
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorElectorDto:
    """Immutable elector frozen when the vote opened."""

    elector: OrganizationGovernanceNamedActorDto
    team_id: UUID
    team_name: str | None
    leadership_revision_at_open: PositiveOrganizationRevision
    standing: OrganizationOrchestratorLeaderStandingEnum
    still_leader: bool

    def to_dict(self) -> OrchestratorElectorDict:
        """Serialize the elector using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase elector dictionary.
        """
        result = OrchestratorElectorDict(
            elector=self.elector.to_dict(),
            teamId=str(self.team_id),
            teamName=self.team_name,
            leadershipRevisionAtOpen=self.leadership_revision_at_open,
            standing=self.standing.value,
            stillLeader=self.still_leader,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorProceedingsDto:
    """Immutable proceedings of an Orchestrator vote."""

    origin: OrganizationRecallOriginEnum
    signal: OrchestratorSignalDto | None
    owner_grounds: str | None
    phase: OrganizationRecallPhaseEnum
    opinions_deadline_ms: TimestampMs
    ballots_deadline_ms: TimestampMs
    ballots_started_at_ms: TimestampMs | None
    void_cause: OrganizationRecallVoidCauseEnum | None

    def to_dict(self) -> OrchestratorProceedingsDict:
        """Serialize the proceedings using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator vote proceedings dictionary.
        """
        result = OrchestratorProceedingsDict(
            origin=self.origin.value,
            signal=self.signal.to_dict() if self.signal is not None else None,
            ownerGrounds=self.owner_grounds,
            phase=self.phase.value,
            opinionsDeadlineMs=self.opinions_deadline_ms,
            ballotsDeadlineMs=self.ballots_deadline_ms,
            ballotsStartedAtMs=self.ballots_started_at_ms,
            voidCause=optional_label(value=self.void_cause),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorMotionDto:
    """Immutable Orchestrator vote with every opinion and ballot act."""

    motion_id: UUID
    organization_id: UUID
    seat_revision: PositiveOrganizationRevision
    subject: OrganizationGovernanceNamedActorDto
    state: OrganizationMotionStateEnum
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    electorate_count: MotionElectorateCount
    required_quorum: MotionRequiredQuorum
    minimum_yes: MotionMinimumYesVotes
    outcome: OrganizationOrchestratorMotionOutcomeEnum | None
    void_reason: OrganizationOrchestratorVoidReasonEnum | None
    tally: OrganizationMotionTallyDto | None
    invalid_count: MotionVoteCount
    electorate: tuple[OrchestratorElectorDto, ...]
    proceedings: OrchestratorProceedingsDto
    opinions: tuple[OrganizationRecallOpinionDto, ...]
    ballot_acts: tuple[OrganizationRecallBallotActDto, ...]
    exclusions: tuple[OrganizationRecallExclusionDto, ...]
    turns: tuple[OrganizationGovernanceTurnDto, ...]

    def to_dict(self) -> OrchestratorMotionDict:
        """Serialize the vote using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator vote dictionary.
        """
        result = OrchestratorMotionDict(
            motionId=str(self.motion_id),
            organizationId=str(self.organization_id),
            seatRevision=self.seat_revision,
            subject=self.subject.to_dict(),
            state=self.state.value,
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
            electorateCount=self.electorate_count,
            requiredQuorum=self.required_quorum,
            minimumYes=self.minimum_yes,
            outcome=optional_label(value=self.outcome),
            voidReason=optional_label(value=self.void_reason),
            tally=self.tally.to_dict() if self.tally is not None else None,
            invalidCount=self.invalid_count,
            electorate=[item.to_dict() for item in self.electorate],
            proceedings=self.proceedings.to_dict(),
            opinions=[item.to_dict() for item in self.opinions],
            ballotActs=[item.to_dict() for item in self.ballot_acts],
            exclusions=[item.to_dict() for item in self.exclusions],
            turns=[item.to_dict() for item in self.turns],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorMotionReadResponseDto:
    """Immutable Orchestrator vote read response."""

    motion: OrchestratorMotionDto

    def to_dict(self) -> OrchestratorMotionReadResponseDict:
        """Serialize the vote read response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator vote read response dictionary.
        """
        result = OrchestratorMotionReadResponseDict(motion=self.motion.to_dict())
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSelectionMemberDto:
    """Immutable member of an Orchestrator selection snapshot."""

    leader: OrganizationGovernanceNamedActorDto
    team_id: UUID
    team_name: str
    leadership_revision_at_open: PositiveOrganizationRevision
    joined_at_ms: TimestampMs
    accepted_count: SuccessorWorkCount
    high_difficulty_accepted_count: SuccessorWorkCount
    accepted_weight: SuccessorWorkCount
    assigned_weight: SuccessorWorkCount
    disqualified_reason: OrganizationOrchestratorDisqualifiedReasonEnum | None
    eligibility: OrganizationOrchestratorMemberEligibilityEnum
    fixed_role: OrganizationOrchestratorFixedRoleEnum | None
    candidacy: OrganizationOrchestratorCandidacyEnum | None
    verifier_pool: OrganizationOrchestratorVerifierPoolEnum | None
    may_verify: bool | None
    result: OrganizationOrchestratorMemberResultEnum | None
    rank: OrchestratorRank | None
    tied: bool
    selected: bool

    def to_dict(self) -> OrchestratorSelectionMemberDict:
        """Serialize the member using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator selection member dictionary.
        """
        result = OrchestratorSelectionMemberDict(
            leader=self.leader.to_dict(),
            teamId=str(self.team_id),
            teamName=self.team_name,
            leadershipRevisionAtOpen=self.leadership_revision_at_open,
            joinedAtMs=self.joined_at_ms,
            acceptedCount=self.accepted_count,
            highDifficultyAcceptedCount=self.high_difficulty_accepted_count,
            acceptedWeight=self.accepted_weight,
            assignedWeight=self.assigned_weight,
            disqualifiedReason=optional_label(value=self.disqualified_reason),
            eligibility=self.eligibility.value,
            fixedRole=optional_label(value=self.fixed_role),
            candidacy=optional_label(value=self.candidacy),
            verifierPool=optional_label(value=self.verifier_pool),
            mayVerify=self.may_verify,
            result=optional_label(value=self.result),
            rank=self.rank,
            tied=self.tied,
            selected=self.selected,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSelectionDto:
    """Immutable Orchestrator selection round."""

    selection_id: UUID
    organization_id: UUID
    replacement_id: UUID
    seat_revision: PositiveOrganizationRevision
    round: SelectionRound
    state: OrganizationSuccessorSelectionStateEnum
    phase: OrganizationSuccessorSelectionPhaseEnum
    verifier: OrganizationGovernanceNamedActorDto | None
    opened_at_ms: TimestampMs
    statements_deadline_ms: TimestampMs
    verification_deadline_ms: TimestampMs
    verification_started_at_ms: TimestampMs | None
    closed_at_ms: TimestampMs | None
    outcome: OrganizationSuccessorSelectionOutcomeEnum | None
    not_selected_reason: OrganizationOrchestratorNotSelectedReasonEnum | None
    void_reason: OrganizationOrchestratorVoidReasonEnum | None
    selected: OrganizationGovernanceNamedActorDto | None
    counts_as_failed_round: bool | None
    members: tuple[OrchestratorSelectionMemberDto, ...]
    statements: tuple[OrganizationSuccessorStatementDto, ...]
    turns: tuple[OrganizationGovernanceTurnDto, ...]

    def to_dict(self) -> OrchestratorSelectionDict:
        """Serialize the selection round using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator selection dictionary.
        """
        result = OrchestratorSelectionDict(
            selectionId=str(self.selection_id),
            organizationId=str(self.organization_id),
            replacementId=str(self.replacement_id),
            seatRevision=self.seat_revision,
            round=self.round,
            state=self.state.value,
            phase=self.phase.value,
            verifier=self.verifier.to_dict() if self.verifier is not None else None,
            openedAtMs=self.opened_at_ms,
            statementsDeadlineMs=self.statements_deadline_ms,
            verificationDeadlineMs=self.verification_deadline_ms,
            verificationStartedAtMs=self.verification_started_at_ms,
            closedAtMs=self.closed_at_ms,
            outcome=optional_label(value=self.outcome),
            notSelectedReason=optional_label(value=self.not_selected_reason),
            voidReason=optional_label(value=self.void_reason),
            selected=self.selected.to_dict() if self.selected is not None else None,
            countsAsFailedRound=self.counts_as_failed_round,
            members=[item.to_dict() for item in self.members],
            statements=[item.to_dict() for item in self.statements],
            turns=[item.to_dict() for item in self.turns],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorSelectionReadResponseDto:
    """Immutable Orchestrator selection read response."""

    selection: OrchestratorSelectionDto

    def to_dict(self) -> OrchestratorSelectionReadResponseDict:
        """Serialize the selection read response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator selection read response dictionary.
        """
        result = OrchestratorSelectionReadResponseDict(selection=self.selection.to_dict())
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorReviewDto:
    """Immutable ORCHESTRATOR_REVIEW detail."""

    signal: OrchestratorSignalDto | None
    owner_grounds: str | None
    prior_motion: OrchestratorMotionDto | None
    prior_decision_id: UUID | None

    def to_dict(self) -> OrchestratorReviewDict:
        """Serialize the review detail using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ORCHESTRATOR_REVIEW detail dictionary.
        """
        result = OrchestratorReviewDict(
            signal=self.signal.to_dict() if self.signal is not None else None,
            ownerGrounds=self.owner_grounds,
            priorMotion=self.prior_motion.to_dict() if self.prior_motion is not None else None,
            priorDecisionId=optional_uuid(value=self.prior_decision_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorAppointmentCandidateDto:
    """Immutable appointment candidate with its statement."""

    member: OrchestratorSelectionMemberDto
    statement: OrganizationSuccessorStatementDto

    def to_dict(self) -> OrchestratorAppointmentCandidateDict:
        """Serialize the candidate using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase appointment candidate dictionary.
        """
        result = OrchestratorAppointmentCandidateDict(
            member=self.member.to_dict(),
            statement=self.statement.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorAppointmentDto:
    """Immutable ORCHESTRATOR_APPOINTMENT detail."""

    selection_id: UUID
    candidates: tuple[OrchestratorAppointmentCandidateDto, ...]

    def to_dict(self) -> OrchestratorAppointmentDict:
        """Serialize the appointment detail using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ORCHESTRATOR_APPOINTMENT detail dictionary.
        """
        result = OrchestratorAppointmentDict(
            selectionId=str(self.selection_id),
            candidates=[item.to_dict() for item in self.candidates],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorStalledDto:
    """Immutable ORCHESTRATOR_SELECTION_STALLED detail."""

    failed_rounds: NonNegativeOrganizationCount
    last_selection_id: UUID | None

    def to_dict(self) -> OrchestratorStalledDict:
        """Serialize the stalled detail using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ORCHESTRATOR_SELECTION_STALLED detail dictionary.
        """
        result = OrchestratorStalledDict(
            failedRounds=self.failed_rounds,
            lastSelectionId=optional_uuid(value=self.last_selection_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorDecisionDto:
    """Immutable Organization-level owner decision."""

    decision_id: UUID
    kind: OrganizationOrchestratorDecisionKindEnum
    cause: OrganizationOrchestratorDecisionCauseEnum
    state: OrganizationOwnerDecisionStateEnum
    seat_revision: PositiveOrganizationRevision
    opened_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    resolution: OrganizationOrchestratorResolutionEnum | None
    appointed: OrganizationGovernanceNamedActorDto | None
    counts_as_retention: bool | None
    allowed_resolutions: tuple[OrganizationOrchestratorResolutionEnum, ...]
    review: OrchestratorReviewDto | None
    appointment: OrchestratorAppointmentDto | None
    stalled: OrchestratorStalledDto | None

    def to_dict(self) -> OrchestratorDecisionDict:
        """Serialize the owner decision using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization-level owner decision dictionary.
        """
        result = OrchestratorDecisionDict(
            decisionId=str(self.decision_id),
            kind=self.kind.value,
            cause=self.cause.value,
            state=self.state.value,
            seatRevision=self.seat_revision,
            openedAtMs=self.opened_at_ms,
            closedAtMs=self.closed_at_ms,
            resolution=optional_label(value=self.resolution),
            appointed=self.appointed.to_dict() if self.appointed is not None else None,
            countsAsRetention=self.counts_as_retention,
            allowedResolutions=[item.value for item in self.allowed_resolutions],
            review=self.review.to_dict() if self.review is not None else None,
            appointment=self.appointment.to_dict() if self.appointment is not None else None,
            stalled=self.stalled.to_dict() if self.stalled is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorDecisionResolveResponseDto:
    """Immutable Organization-level owner decision resolve response."""

    decision: OrchestratorDecisionDto
    replayed: bool

    def to_dict(self) -> OrchestratorDecisionResolveResponseDict:
        """Serialize the resolve response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision resolve response dictionary.
        """
        result = OrchestratorDecisionResolveResponseDict(
            decision=self.decision.to_dict(),
            replayed=self.replayed,
        )
        return result
