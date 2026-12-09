"""Immutable DTOs for native Organization Team governance commands and projections."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationTeamLeadershipDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationGovernanceMutationResponseDict,
    OrganizationMotionBallotDict,
    OrganizationMotionBallotRecordRequestDict,
    OrganizationMotionCloseRequestDict,
    OrganizationMotionDict,
    OrganizationMotionReadResponseDict,
    OrganizationMotionRosterEntryDict,
    OrganizationMotionSummaryDict,
    OrganizationMotionTallyDict,
    OrganizationOwnerDecisionDict,
    OrganizationOwnerDecisionResolveRequestDict,
    OrganizationRecallOpenRequestDict,
    OrganizationSuccessorAdvanceRequestDict,
    OrganizationSuccessorPolicyDict,
    OrganizationSuccessorSelectionSummaryDict,
    OrganizationSuccessorWaitingDict,
    OrganizationTeamGovernanceDict,
    OrganizationTeamGovernanceReadResponseDict,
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
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationMotionEligibilityEnum,
    OrganizationMotionKindEnum,
    OrganizationMotionOutcomeEnum,
    OrganizationMotionPositionEnum,
    OrganizationMotionStateEnum,
    OrganizationMotionVoidReasonEnum,
    OrganizationOwnerDecisionKindEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationOwnerResolutionEnum,
    OrganizationSuccessorNotSelectedReasonEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
    OrganizationSuccessorSelectionPhaseEnum,
    OrganizationSuccessorSelectionStateEnum,
    OrganizationSuccessorSelectionVoidReasonEnum,
    OrganizationSuccessorStandingEnum,
    OrganizationSuccessorWaitingReasonEnum,
)


def optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


def optional_label(value: StrEnum | None) -> str | None:
    result = value.value if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRecallOpenCommandDto:
    """Immutable recall open command."""

    request_id: UUID
    motion_id: UUID
    expected_leadership_revision: PositiveOrganizationRevision

    def to_dict(self) -> OrganizationRecallOpenRequestDict:
        """Serialize the recall open command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall open request dictionary.
        """
        result = OrganizationRecallOpenRequestDict(
            requestId=str(self.request_id),
            motionId=str(self.motion_id),
            expectedLeadershipRevision=self.expected_leadership_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionBallotRecordCommandDto:
    """Immutable ballot record command."""

    request_id: UUID
    voter_participation_id: UUID
    choice: OrganizationBallotChoiceEnum

    def to_dict(self) -> OrganizationMotionBallotRecordRequestDict:
        """Serialize the ballot command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ballot record request dictionary.
        """
        result = OrganizationMotionBallotRecordRequestDict(
            requestId=str(self.request_id),
            voterParticipationId=str(self.voter_participation_id),
            choice=self.choice.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionCloseCommandDto:
    """Immutable motion close command."""

    request_id: UUID
    expected_leadership_revision: PositiveOrganizationRevision

    def to_dict(self) -> OrganizationMotionCloseRequestDict:
        """Serialize the close command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase motion close request dictionary.
        """
        result = OrganizationMotionCloseRequestDict(
            requestId=str(self.request_id),
            expectedLeadershipRevision=self.expected_leadership_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorAdvanceCommandDto:
    """Immutable successor advance command."""

    request_id: UUID

    def to_dict(self) -> OrganizationSuccessorAdvanceRequestDict:
        """Serialize the advance command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor advance request dictionary.
        """
        result = OrganizationSuccessorAdvanceRequestDict(requestId=str(self.request_id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationOwnerDecisionResolveCommandDto:
    """Immutable owner decision resolve command."""

    request_id: UUID
    resolution: OrganizationOwnerResolutionEnum

    def to_dict(self) -> OrganizationOwnerDecisionResolveRequestDict:
        """Serialize the resolve command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision resolve request dictionary.
        """
        result = OrganizationOwnerDecisionResolveRequestDict(
            requestId=str(self.request_id),
            resolution=self.resolution.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionTallyDto:
    """Immutable closed ballot tally."""

    yes_count: MotionVoteCount
    no_count: MotionVoteCount
    abstain_count: MotionVoteCount
    absent_count: MotionVoteCount

    def to_dict(self) -> OrganizationMotionTallyDict:
        """Serialize the tally using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase tally dictionary.
        """
        result = OrganizationMotionTallyDict(
            yesCount=self.yes_count,
            noCount=self.no_count,
            abstainCount=self.abstain_count,
            absentCount=self.absent_count,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionRosterEntryDto:
    """Immutable frozen roster entry of one motion."""

    participation_id: UUID
    profile_id: UUID
    joined_at_ms: TimestampMs
    joined: bool
    position: OrganizationMotionPositionEnum
    eligibility: OrganizationMotionEligibilityEnum
    performance_disposition_id: UUID | None
    accepted_weight: MotionPerformanceWeight | None
    obligation_weight: MotionPerformanceWeight | None

    def to_dict(self) -> OrganizationMotionRosterEntryDict:
        """Serialize the roster entry using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase roster entry dictionary.
        """
        result = OrganizationMotionRosterEntryDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
            joinedAtMs=self.joined_at_ms,
            joined=self.joined,
            position=self.position.value,
            eligibility=self.eligibility.value,
            performanceDispositionId=optional_uuid(value=self.performance_disposition_id),
            acceptedWeight=self.accepted_weight,
            obligationWeight=self.obligation_weight,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionBallotDto:
    """Immutable ballot of one frozen electorate member."""

    voter_participation_id: UUID
    voter_profile_id: UUID
    sequence: MotionBallotSequence
    choice: OrganizationBallotChoiceEnum
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationMotionBallotDict:
        """Serialize the ballot using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ballot dictionary.
        """
        result = OrganizationMotionBallotDict(
            voterParticipationId=str(self.voter_participation_id),
            voterProfileId=str(self.voter_profile_id),
            sequence=self.sequence,
            choice=self.choice.value,
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionDto:
    """Immutable recall motion or legacy closed successor election."""

    motion_id: UUID
    organization_id: UUID
    team_id: UUID
    kind: OrganizationMotionKindEnum
    state: OrganizationMotionStateEnum
    revision: MotionRevision
    leadership_revision_at_open: PositiveOrganizationRevision
    leadership_revision_after: PositiveOrganizationRevision | None
    incumbent_participation_id: UUID | None
    incumbent_profile_id: UUID | None
    nominee_participation_id: UUID | None
    nominee_profile_id: UUID | None
    registered_member_count: MotionRegisteredMemberCount
    incumbent_included: bool
    electorate_count: MotionElectorateCount
    required_quorum: MotionRequiredQuorum
    minimum_yes_votes: MotionMinimumYesVotes
    opened_at_ms: TimestampMs
    deadline_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    outcome: OrganizationMotionOutcomeEnum | None
    void_reason: OrganizationMotionVoidReasonEnum | None
    lockout_until_ms: TimestampMs | None
    tally: OrganizationMotionTallyDto | None
    roster: tuple[OrganizationMotionRosterEntryDto, ...]
    ballots: tuple[OrganizationMotionBallotDto, ...]

    def to_dict(self) -> OrganizationMotionDict:
        """Serialize the motion using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase motion dictionary.
        """
        result = OrganizationMotionDict(
            motionId=str(self.motion_id),
            organizationId=str(self.organization_id),
            teamId=str(self.team_id),
            kind=self.kind.value,
            state=self.state.value,
            revision=self.revision,
            leadershipRevisionAtOpen=self.leadership_revision_at_open,
            leadershipRevisionAfter=self.leadership_revision_after,
            incumbentParticipationId=optional_uuid(value=self.incumbent_participation_id),
            incumbentProfileId=optional_uuid(value=self.incumbent_profile_id),
            nomineeParticipationId=optional_uuid(value=self.nominee_participation_id),
            nomineeProfileId=optional_uuid(value=self.nominee_profile_id),
            registeredMemberCount=self.registered_member_count,
            incumbentIncluded=self.incumbent_included,
            electorateCount=self.electorate_count,
            requiredQuorum=self.required_quorum,
            minimumYesVotes=self.minimum_yes_votes,
            openedAtMs=self.opened_at_ms,
            deadlineAtMs=self.deadline_at_ms,
            closedAtMs=self.closed_at_ms,
            outcome=optional_label(value=self.outcome),
            voidReason=optional_label(value=self.void_reason),
            lockoutUntilMs=self.lockout_until_ms,
            tally=self.tally.to_dict() if self.tally is not None else None,
            roster=[item.to_dict() for item in self.roster],
            ballots=[item.to_dict() for item in self.ballots],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionSummaryDto:
    """Immutable motion summary row."""

    motion_id: UUID
    kind: OrganizationMotionKindEnum
    state: OrganizationMotionStateEnum
    outcome: OrganizationMotionOutcomeEnum | None
    void_reason: OrganizationMotionVoidReasonEnum | None
    opened_at_ms: TimestampMs
    deadline_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    lockout_until_ms: TimestampMs | None

    def to_dict(self) -> OrganizationMotionSummaryDict:
        """Serialize the motion summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase motion summary dictionary.
        """
        result = OrganizationMotionSummaryDict(
            motionId=str(self.motion_id),
            kind=self.kind.value,
            state=self.state.value,
            outcome=optional_label(value=self.outcome),
            voidReason=optional_label(value=self.void_reason),
            openedAtMs=self.opened_at_ms,
            deadlineAtMs=self.deadline_at_ms,
            closedAtMs=self.closed_at_ms,
            lockoutUntilMs=self.lockout_until_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorSelectionSummaryDto:
    """Immutable successor selection summary row."""

    selection_id: UUID
    round: SelectionRound
    state: OrganizationSuccessorSelectionStateEnum
    phase: OrganizationSuccessorSelectionPhaseEnum
    outcome: OrganizationSuccessorSelectionOutcomeEnum | None
    not_selected_reason: OrganizationSuccessorNotSelectedReasonEnum | None
    void_reason: OrganizationSuccessorSelectionVoidReasonEnum | None
    selected_participation_id: UUID | None
    opened_at_ms: TimestampMs
    statements_deadline_ms: TimestampMs
    verification_deadline_ms: TimestampMs
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationSuccessorSelectionSummaryDict:
        """Serialize the selection summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor selection summary dictionary.
        """
        result = OrganizationSuccessorSelectionSummaryDict(
            selectionId=str(self.selection_id),
            round=self.round,
            state=self.state.value,
            phase=self.phase.value,
            outcome=optional_label(value=self.outcome),
            notSelectedReason=optional_label(value=self.not_selected_reason),
            voidReason=optional_label(value=self.void_reason),
            selectedParticipationId=optional_uuid(value=self.selected_participation_id),
            openedAtMs=self.opened_at_ms,
            statementsDeadlineMs=self.statements_deadline_ms,
            verificationDeadlineMs=self.verification_deadline_ms,
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationOwnerDecisionDto:
    """Immutable owner decision."""

    decision_id: UUID
    kind: OrganizationOwnerDecisionKindEnum
    state: OrganizationOwnerDecisionStateEnum
    leadership_revision_at_open: PositiveOrganizationRevision
    opening_selection_id: UUID | None
    opened_at_ms: TimestampMs
    resolution: OrganizationOwnerResolutionEnum | None
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationOwnerDecisionDict:
        """Serialize the owner decision using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision dictionary.
        """
        result = OrganizationOwnerDecisionDict(
            decisionId=str(self.decision_id),
            kind=self.kind.value,
            state=self.state.value,
            leadershipRevisionAtOpen=self.leadership_revision_at_open,
            openingSelectionId=optional_uuid(value=self.opening_selection_id),
            openedAtMs=self.opened_at_ms,
            resolution=optional_label(value=self.resolution),
            closedAtMs=self.closed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorWaitingDto:
    """Immutable reason a WAITING_REOPEN Team waits."""

    reason: OrganizationSuccessorWaitingReasonEnum
    reopen_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationSuccessorWaitingDict:
        """Serialize the waiting state using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor waiting dictionary.
        """
        result = OrganizationSuccessorWaitingDict(
            reason=self.reason.value,
            reopenAtMs=self.reopen_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorPolicyDto:
    """Immutable successor qualification thresholds."""

    min_accepted: SuccessorPolicyThreshold
    min_high_difficulty_accepted: SuccessorPolicyThreshold
    high_difficulty_stars: SuccessorPolicyThreshold
    min_rate_percent: SuccessorPolicyThreshold
    max_stars: SuccessorPolicyThreshold

    def to_dict(self) -> OrganizationSuccessorPolicyDict:
        """Serialize the thresholds using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor policy dictionary.
        """
        result = OrganizationSuccessorPolicyDict(
            minAccepted=self.min_accepted,
            minHighDifficultyAccepted=self.min_high_difficulty_accepted,
            highDifficultyStars=self.high_difficulty_stars,
            minRatePercent=self.min_rate_percent,
            maxStars=self.max_stars,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamGovernanceDto:
    """Immutable governance state of one Team."""

    open_motion: OrganizationMotionSummaryDto | None
    recall_locked_until_ms: TimestampMs | None
    open_selection: OrganizationSuccessorSelectionSummaryDto | None
    owner_decision: OrganizationOwnerDecisionDto | None
    successor_standing: OrganizationSuccessorStandingEnum
    successor_waiting: OrganizationSuccessorWaitingDto | None
    successor_policy: OrganizationSuccessorPolicyDto

    def to_dict(self) -> OrganizationTeamGovernanceDict:
        """Serialize the governance state using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team governance dictionary.
        """
        result = OrganizationTeamGovernanceDict(
            openMotion=self.open_motion.to_dict() if self.open_motion is not None else None,
            recallLockedUntilMs=self.recall_locked_until_ms,
            openSelection=self.open_selection.to_dict()
            if self.open_selection is not None
            else None,
            ownerDecision=self.owner_decision.to_dict()
            if self.owner_decision is not None
            else None,
            successorStanding=self.successor_standing.value,
            successorWaiting=self.successor_waiting.to_dict()
            if self.successor_waiting is not None
            else None,
            successorPolicy=self.successor_policy.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceMutationResponseDto:
    """Immutable governance command result or idempotent replay."""

    motion: OrganizationMotionDto
    leadership: OrganizationTeamLeadershipDto
    replayed: bool

    def to_dict(self) -> OrganizationGovernanceMutationResponseDict:
        """Serialize the command result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase governance command response dictionary.
        """
        result = OrganizationGovernanceMutationResponseDict(
            motion=self.motion.to_dict(),
            leadership=self.leadership.to_dict(),
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamGovernanceReadResponseDto:
    """Immutable Team governance read."""

    team_id: UUID
    leadership: OrganizationTeamLeadershipDto
    governance: OrganizationTeamGovernanceDto
    motions: tuple[OrganizationMotionSummaryDto, ...]
    selections: tuple[OrganizationSuccessorSelectionSummaryDto, ...]

    def to_dict(self) -> OrganizationTeamGovernanceReadResponseDict:
        """Serialize the Team governance read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team governance read response dictionary.
        """
        result = OrganizationTeamGovernanceReadResponseDict(
            teamId=str(self.team_id),
            leadership=self.leadership.to_dict(),
            governance=self.governance.to_dict(),
            motions=[item.to_dict() for item in self.motions],
            selections=[item.to_dict() for item in self.selections],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMotionReadResponseDto:
    """Immutable single motion read."""

    motion: OrganizationMotionDto

    def to_dict(self) -> OrganizationMotionReadResponseDict:
        """Serialize the motion read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase motion read response dictionary.
        """
        result = OrganizationMotionReadResponseDict(motion=self.motion.to_dict())
        return result
