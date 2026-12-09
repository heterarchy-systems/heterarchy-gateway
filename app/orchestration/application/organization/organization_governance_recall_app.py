"""Source-preserving conversion of recall records, governance actors and turns into DTOs."""

from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceActorDto,
    OrganizationGovernanceNamedActorDto,
    OrganizationGovernanceTurnDto,
    OrganizationRecallBallotActDto,
    OrganizationRecallExclusionDto,
    OrganizationRecallOpinionDto,
    OrganizationRecallProceedingsDto,
    OrganizationRecallReviewDto,
    OrganizationRecallSignalDto,
    OrganizationRecallSignalFactsDto,
)
from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceActorSchema,
    OrganizationGovernanceNamedActorSchema,
    OrganizationGovernanceTurnSchema,
    OrganizationRecallBallotActSchema,
    OrganizationRecallExclusionSchema,
    OrganizationRecallOpinionSchema,
    OrganizationRecallProceedingsSchema,
    OrganizationRecallReviewSchema,
    OrganizationRecallSignalSchema,
)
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


def to_actor_dto(actor: OrganizationGovernanceActorSchema) -> OrganizationGovernanceActorDto:
    """Convert one validated governance actor.

    Args:
        actor: Strictly validated actor.
    Return:
        Immutable actor DTO.
    """
    result = OrganizationGovernanceActorDto(
        participation_id=actor.participation_id,
        profile_id=actor.profile_id,
    )
    return result


def to_named_actor_dto(
    actor: OrganizationGovernanceNamedActorSchema,
) -> OrganizationGovernanceNamedActorDto:
    """Convert one validated named governance actor.

    Args:
        actor: Strictly validated named actor.
    Return:
        Immutable named actor DTO.
    """
    result = OrganizationGovernanceNamedActorDto(
        participation_id=actor.participation_id,
        profile_id=actor.profile_id,
        display_name=actor.display_name,
    )
    return result


def to_turn_dto(turn: OrganizationGovernanceTurnSchema) -> OrganizationGovernanceTurnDto:
    """Convert one validated governance turn of a selection or a recall.

    Args:
        turn: Strictly validated governance turn.
    Return:
        Immutable governance turn DTO.
    """
    result = OrganizationGovernanceTurnDto(
        turn_id=turn.turn_id,
        subject_kind=OrganizationGovernanceTurnSubjectKindEnum(turn.subject_kind),
        subject_id=turn.subject_id,
        actor=to_actor_dto(actor=turn.actor),
        attempt=turn.attempt,
        state=OrganizationGovernanceTurnStateEnum(turn.state),
        engine=turn.engine,
        model=turn.model,
        run_id=turn.run_id,
        failure_code=turn.failure_code,
        release_count=turn.release_count,
        last_release_code=turn.last_release_code,
        created_at_ms=turn.created_at_ms,
        finished_at_ms=turn.finished_at_ms,
    )
    return result


def to_signal_dto(signal: OrganizationRecallSignalSchema) -> OrganizationRecallSignalDto:
    """Convert one validated recall signal with its typed facts.

    Args:
        signal: Strictly validated recall signal.
    Return:
        Immutable recall signal DTO.
    """
    facts = signal.facts
    close_reason = signal.close_reason
    result = OrganizationRecallSignalDto(
        signal_id=signal.signal_id,
        kind=OrganizationRecallSignalKindEnum(signal.kind),
        grounds_key=signal.grounds_key,
        leader_participation_id=signal.leader_participation_id,
        leadership_revision=signal.leadership_revision,
        facts=OrganizationRecallSignalFactsDto(
            mission_id=facts.mission_id,
            disposition_id=facts.disposition_id,
            plan_id=facts.plan_id,
            plan_revision=facts.plan_revision,
            accepted_stars=facts.accepted_stars,
            total_stars=facts.total_stars,
            obligations=facts.obligations,
            plan_started_at_ms=facts.plan_started_at_ms,
            decided_at_ms=facts.decided_at_ms,
        ),
        detected_at_ms=signal.detected_at_ms,
        state=OrganizationRecallSignalStateEnum(signal.state),
        motion_id=signal.motion_id,
        decision_id=signal.decision_id,
        close_reason=OrganizationRecallSignalCloseReasonEnum(close_reason)
        if close_reason is not None
        else None,
        retry_after_ms=signal.retry_after_ms,
        closed_at_ms=signal.closed_at_ms,
    )
    return result


def to_proceedings_dto(
    proceedings: OrganizationRecallProceedingsSchema,
) -> OrganizationRecallProceedingsDto:
    """Convert the validated proceedings of an agent-driven recall.

    Args:
        proceedings: Strictly validated recall proceedings.
    Return:
        Immutable recall proceedings DTO.
    """
    signal = proceedings.signal
    void_cause = proceedings.void_cause
    result = OrganizationRecallProceedingsDto(
        origin=OrganizationRecallOriginEnum(proceedings.origin),
        signal=to_signal_dto(signal=signal) if signal is not None else None,
        owner_grounds=proceedings.owner_grounds,
        phase=OrganizationRecallPhaseEnum(proceedings.phase),
        opinions_deadline_ms=proceedings.opinions_deadline_ms,
        ballots_deadline_ms=proceedings.ballots_deadline_ms,
        ballots_started_at_ms=proceedings.ballots_started_at_ms,
        void_cause=OrganizationRecallVoidCauseEnum(void_cause) if void_cause is not None else None,
    )
    return result


def to_opinion_dto(opinion: OrganizationRecallOpinionSchema) -> OrganizationRecallOpinionDto:
    """Convert one validated elector opinion.

    Args:
        opinion: Strictly validated recall opinion.
    Return:
        Immutable recall opinion DTO.
    """
    result = OrganizationRecallOpinionDto(
        author=to_named_actor_dto(actor=opinion.author),
        turn_id=opinion.turn_id,
        opinion=opinion.opinion,
        recorded_at_ms=opinion.recorded_at_ms,
    )
    return result


def to_ballot_act_dto(act: OrganizationRecallBallotActSchema) -> OrganizationRecallBallotActDto:
    """Convert one validated recall ballot act.

    Args:
        act: Strictly validated recall ballot act.
    Return:
        Immutable recall ballot act DTO.
    """
    invalid_code = act.invalid_code
    result = OrganizationRecallBallotActDto(
        voter=to_named_actor_dto(actor=act.voter),
        turn_id=act.turn_id,
        kind=OrganizationRecallActKindEnum(act.kind),
        reason=act.reason,
        invalid_code=OrganizationRecallInvalidCodeEnum(invalid_code)
        if invalid_code is not None
        else None,
        recorded_at_ms=act.recorded_at_ms,
    )
    return result


def to_exclusion_dto(
    exclusion: OrganizationRecallExclusionSchema,
) -> OrganizationRecallExclusionDto:
    """Convert one validated electorate exclusion.

    Args:
        exclusion: Strictly validated recall exclusion.
    Return:
        Immutable recall exclusion DTO.
    """
    result = OrganizationRecallExclusionDto(
        member=to_named_actor_dto(actor=exclusion.member),
        reason=OrganizationRecallExclusionReasonEnum(exclusion.reason),
    )
    return result


def to_review_dto(review: OrganizationRecallReviewSchema) -> OrganizationRecallReviewDto:
    """Convert the validated cause and facts of a RECALL_REVIEW decision.

    Args:
        review: Strictly validated recall review.
    Return:
        Immutable recall review DTO.
    """
    result = OrganizationRecallReviewDto(
        decision_id=review.decision_id,
        cause=OrganizationRecallReviewCauseEnum(review.cause),
        leader_participation_id=review.leader_participation_id,
        leadership_revision=review.leadership_revision,
        signal=to_signal_dto(signal=review.signal),
        prior_motion_id=review.prior_motion_id,
        prior_decision_id=review.prior_decision_id,
    )
    return result
