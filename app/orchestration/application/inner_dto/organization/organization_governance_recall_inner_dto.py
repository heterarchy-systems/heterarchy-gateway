"""Immutable DTOs for agent-run recall records and the governance actors and turns.

Actors and turns are shared by recalls and successor selections; this module sits below both.
"""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.orchestration.application.inner_dto.types.organization.organization_native_governance_recall_types import (
    OrganizationGovernanceActorDict,
    OrganizationGovernanceNamedActorDict,
    OrganizationGovernanceTurnDict,
    OrganizationRecallBallotActDict,
    OrganizationRecallExclusionDict,
    OrganizationRecallOpinionDict,
    OrganizationRecallProceedingsDict,
    OrganizationRecallReviewDict,
    OrganizationRecallSignalDict,
    OrganizationRecallSignalFactsDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnReleaseCount,
    RecallFactCount,
)
from app.orchestration.schema.types.organization_types import PositiveOrganizationRevision
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceTurnStateEnum,
    OrganizationGovernanceTurnSubjectKindEnum,
    OrganizationRecallActKindEnum,
    OrganizationRecallExclusionReasonEnum,
    OrganizationRecallInvalidCodeEnum,
    OrganizationRecallOriginEnum,
    OrganizationRecallPhaseEnum,
    OrganizationRecallReviewCauseEnum,
    OrganizationRecallSignalCloseReasonEnum,
    OrganizationRecallSignalKindEnum,
    OrganizationRecallSignalStateEnum,
    OrganizationRecallVoidCauseEnum,
)


def optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


def optional_label(value: StrEnum | None) -> str | None:
    result = value.value if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceActorDto:
    """Immutable participant of a governance record."""

    participation_id: UUID
    profile_id: UUID

    def to_dict(self) -> OrganizationGovernanceActorDict:
        """Serialize the actor using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase governance actor dictionary.
        """
        result = OrganizationGovernanceActorDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceNamedActorDto:
    """Immutable participant of a recall record with the profile display name."""

    participation_id: UUID
    profile_id: UUID
    display_name: str | None

    def to_dict(self) -> OrganizationGovernanceNamedActorDict:
        """Serialize the named actor using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase named governance actor dictionary.
        """
        result = OrganizationGovernanceNamedActorDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
            displayName=self.display_name,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceTurnDto:
    """Immutable backend-driven governance turn."""

    turn_id: UUID
    subject_kind: OrganizationGovernanceTurnSubjectKindEnum
    subject_id: UUID
    actor: OrganizationGovernanceActorDto
    attempt: GovernanceTurnAttempt
    state: OrganizationGovernanceTurnStateEnum
    engine: str | None
    model: str | None
    run_id: UUID | None
    failure_code: str | None
    release_count: GovernanceTurnReleaseCount
    last_release_code: str | None
    created_at_ms: TimestampMs
    finished_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationGovernanceTurnDict:
        """Serialize the turn using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase governance turn dictionary.
        """
        result = OrganizationGovernanceTurnDict(
            turnId=str(self.turn_id),
            subjectKind=self.subject_kind.value,
            subjectId=str(self.subject_id),
            actor=self.actor.to_dict(),
            attempt=self.attempt,
            state=self.state.value,
            engine=self.engine,
            model=self.model,
            runId=optional_uuid(value=self.run_id),
            failureCode=self.failure_code,
            releaseCount=self.release_count,
            lastReleaseCode=self.last_release_code,
            createdAtMs=self.created_at_ms,
            finishedAtMs=self.finished_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRecallSignalFactsDto:
    """Immutable POOR_MISSION_RESULT facts."""

    mission_id: UUID
    disposition_id: UUID
    plan_id: UUID
    plan_revision: PositiveOrganizationRevision
    accepted_stars: RecallFactCount
    total_stars: RecallFactCount
    obligations: RecallFactCount
    plan_started_at_ms: TimestampMs
    decided_at_ms: TimestampMs

    def to_dict(self) -> OrganizationRecallSignalFactsDict:
        """Serialize the facts using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase signal facts dictionary.
        """
        result = OrganizationRecallSignalFactsDict(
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
class OrganizationRecallSignalDto:
    """Immutable recall signal with its facts."""

    signal_id: UUID
    kind: OrganizationRecallSignalKindEnum
    grounds_key: UUID
    leader_participation_id: UUID
    leadership_revision: PositiveOrganizationRevision
    facts: OrganizationRecallSignalFactsDto
    detected_at_ms: TimestampMs
    state: OrganizationRecallSignalStateEnum
    motion_id: UUID | None
    decision_id: UUID | None
    close_reason: OrganizationRecallSignalCloseReasonEnum | None
    retry_after_ms: TimestampMs | None
    closed_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationRecallSignalDict:
        """Serialize the signal using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall signal dictionary.
        """
        result = OrganizationRecallSignalDict(
            signalId=str(self.signal_id),
            kind=self.kind.value,
            groundsKey=str(self.grounds_key),
            leaderParticipationId=str(self.leader_participation_id),
            leadershipRevision=self.leadership_revision,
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
class OrganizationRecallProceedingsDto:
    """Immutable proceedings of an agent-driven recall."""

    origin: OrganizationRecallOriginEnum
    signal: OrganizationRecallSignalDto | None
    owner_grounds: str | None
    phase: OrganizationRecallPhaseEnum
    opinions_deadline_ms: TimestampMs
    ballots_deadline_ms: TimestampMs
    ballots_started_at_ms: TimestampMs | None
    void_cause: OrganizationRecallVoidCauseEnum | None

    def to_dict(self) -> OrganizationRecallProceedingsDict:
        """Serialize the proceedings using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall proceedings dictionary.
        """
        result = OrganizationRecallProceedingsDict(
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
class OrganizationRecallOpinionDto:
    """Immutable elector opinion on a recall."""

    author: OrganizationGovernanceNamedActorDto
    turn_id: UUID
    opinion: str
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationRecallOpinionDict:
        """Serialize the opinion using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall opinion dictionary.
        """
        result = OrganizationRecallOpinionDict(
            author=self.author.to_dict(),
            turnId=str(self.turn_id),
            opinion=self.opinion,
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRecallBallotActDto:
    """Immutable recall ballot act, valid or INVALID."""

    voter: OrganizationGovernanceNamedActorDto
    turn_id: UUID | None
    kind: OrganizationRecallActKindEnum
    reason: str | None
    invalid_code: OrganizationRecallInvalidCodeEnum | None
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationRecallBallotActDict:
        """Serialize the ballot act using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall ballot act dictionary.
        """
        result = OrganizationRecallBallotActDict(
            voter=self.voter.to_dict(),
            turnId=optional_uuid(value=self.turn_id),
            kind=self.kind.value,
            reason=self.reason,
            invalidCode=optional_label(value=self.invalid_code),
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRecallExclusionDto:
    """Immutable member left out of a recall electorate."""

    member: OrganizationGovernanceNamedActorDto
    reason: OrganizationRecallExclusionReasonEnum

    def to_dict(self) -> OrganizationRecallExclusionDict:
        """Serialize the exclusion using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase recall exclusion dictionary.
        """
        result = OrganizationRecallExclusionDict(
            member=self.member.to_dict(),
            reason=self.reason.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRecallReviewDto:
    """Immutable cause and facts of a RECALL_REVIEW owner decision."""

    decision_id: UUID
    cause: OrganizationRecallReviewCauseEnum
    leader_participation_id: UUID
    leadership_revision: PositiveOrganizationRevision
    signal: OrganizationRecallSignalDto
    prior_motion_id: UUID | None
    prior_decision_id: UUID | None

    def to_dict(self) -> OrganizationRecallReviewDict:
        """Serialize the review using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase RECALL_REVIEW cause dictionary.
        """
        result = OrganizationRecallReviewDict(
            decisionId=str(self.decision_id),
            cause=self.cause.value,
            leaderParticipationId=str(self.leader_participation_id),
            leadershipRevision=self.leadership_revision,
            signal=self.signal.to_dict(),
            priorMotionId=optional_uuid(value=self.prior_motion_id),
            priorDecisionId=optional_uuid(value=self.prior_decision_id),
        )
        return result
