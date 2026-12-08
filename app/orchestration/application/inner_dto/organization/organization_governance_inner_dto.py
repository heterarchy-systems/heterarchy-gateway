"""Immutable DTOs for native Organization Team governance commands and projections."""

from dataclasses import dataclass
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
    OrganizationRecallOpenRequestDict,
    OrganizationSuccessorElectionOpenRequestDict,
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
)


def _optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


def _optional_label(
    value: OrganizationMotionOutcomeEnum | OrganizationMotionVoidReasonEnum | None,
) -> str | None:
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
class OrganizationSuccessorElectionOpenCommandDto:
    """Immutable successor election open command."""

    request_id: UUID
    motion_id: UUID
    expected_leadership_revision: PositiveOrganizationRevision
    nominee_participation_id: UUID

    def to_dict(self) -> OrganizationSuccessorElectionOpenRequestDict:
        """Serialize the successor election open command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor election open request dictionary.
        """
        result = OrganizationSuccessorElectionOpenRequestDict(
            requestId=str(self.request_id),
            motionId=str(self.motion_id),
            expectedLeadershipRevision=self.expected_leadership_revision,
            nomineeParticipationId=str(self.nominee_participation_id),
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
            performanceDispositionId=_optional_uuid(value=self.performance_disposition_id),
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
    """Immutable recall or successor election motion."""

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
            incumbentParticipationId=_optional_uuid(value=self.incumbent_participation_id),
            incumbentProfileId=_optional_uuid(value=self.incumbent_profile_id),
            nomineeParticipationId=_optional_uuid(value=self.nominee_participation_id),
            nomineeProfileId=_optional_uuid(value=self.nominee_profile_id),
            registeredMemberCount=self.registered_member_count,
            incumbentIncluded=self.incumbent_included,
            electorateCount=self.electorate_count,
            requiredQuorum=self.required_quorum,
            minimumYesVotes=self.minimum_yes_votes,
            openedAtMs=self.opened_at_ms,
            deadlineAtMs=self.deadline_at_ms,
            closedAtMs=self.closed_at_ms,
            outcome=_optional_label(value=self.outcome),
            voidReason=_optional_label(value=self.void_reason),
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
            outcome=_optional_label(value=self.outcome),
            voidReason=_optional_label(value=self.void_reason),
            openedAtMs=self.opened_at_ms,
            deadlineAtMs=self.deadline_at_ms,
            closedAtMs=self.closed_at_ms,
            lockoutUntilMs=self.lockout_until_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamGovernanceDto:
    """Immutable governance state of one Team."""

    open_motion: OrganizationMotionSummaryDto | None
    recall_locked_until_ms: TimestampMs | None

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
