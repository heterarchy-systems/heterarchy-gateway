"""Source-preserving conversion of Organization-level votes, selection rounds and decisions."""

from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_orchestrator_record_inner_dto import (
    OrchestratorAppointmentCandidateDto,
    OrchestratorAppointmentDto,
    OrchestratorDecisionDto,
    OrchestratorElectorDto,
    OrchestratorMotionDto,
    OrchestratorPoorDirectResultFactsDto,
    OrchestratorProceedingsDto,
    OrchestratorReviewDto,
    OrchestratorSelectionDto,
    OrchestratorSelectionMemberDto,
    OrchestratorSignalDto,
    OrchestratorSignalFactsDto,
    OrchestratorStalledDto,
    OrchestratorVerifierMistakeDto,
    OrchestratorVerifierStandingLostFactsDto,
)
from app.orchestration.application.organization.organization_governance_app import (
    to_statement_dto,
    to_tally_dto,
)
from app.orchestration.application.organization.organization_governance_recall_app import (
    to_ballot_act_dto,
    to_exclusion_dto,
    to_named_actor_dto,
    to_opinion_dto,
    to_turn_dto,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionSchema,
    OrchestratorPoorDirectResultFactsSchema,
    OrchestratorProceedingsSchema,
    OrchestratorSignalFactsSchema,
    OrchestratorSignalSchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorAppointmentSchema,
    OrchestratorDecisionSchema,
    OrchestratorReviewSchema,
    OrchestratorSelectionMemberSchema,
    OrchestratorSelectionSchema,
    OrchestratorStalledSchema,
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


def _to_facts_dto(facts: OrchestratorSignalFactsSchema) -> OrchestratorSignalFactsDto:
    if isinstance(facts, OrchestratorPoorDirectResultFactsSchema):
        return OrchestratorPoorDirectResultFactsDto(
            team_id=facts.team_id,
            team_name=facts.team_name,
            leadership_revision=facts.leadership_revision,
            mission_id=facts.mission_id,
            disposition_id=facts.disposition_id,
            plan_id=facts.plan_id,
            plan_revision=facts.plan_revision,
            accepted_stars=facts.accepted_stars,
            total_stars=facts.total_stars,
            obligations=facts.obligations,
            plan_started_at_ms=facts.plan_started_at_ms,
            decided_at_ms=facts.decided_at_ms,
        )
    result = OrchestratorVerifierStandingLostFactsDto(
        baseline_ms=facts.baseline_ms,
        mistakes=tuple(
            OrchestratorVerifierMistakeDto(
                selection_id=item.selection_id,
                team_id=item.team_id,
                leader=to_named_actor_dto(actor=item.leader),
                selection_opened_at_ms=item.selection_opened_at_ms,
                fact=OrganizationOrchestratorMistakeFactEnum(item.fact),
                fact_id=item.fact_id,
                fact_at_ms=item.fact_at_ms,
            )
            for item in facts.mistakes
        ),
    )
    return result


def to_orchestrator_signal_dto(signal: OrchestratorSignalSchema) -> OrchestratorSignalDto:
    """Convert one validated Orchestrator signal with its typed facts.

    Args:
        signal: Strictly validated Orchestrator signal.
    Return:
        Immutable Orchestrator signal DTO.
    """
    close_reason = signal.close_reason
    result = OrchestratorSignalDto(
        signal_id=signal.signal_id,
        kind=OrganizationOrchestratorSignalKindEnum(signal.kind),
        grounds_key=signal.grounds_key,
        seat_revision=signal.seat_revision,
        orchestrator_participation_id=signal.orchestrator_participation_id,
        facts=_to_facts_dto(facts=signal.facts),
        detected_at_ms=signal.detected_at_ms,
        state=OrganizationRecallSignalStateEnum(signal.state),
        motion_id=signal.motion_id,
        decision_id=signal.decision_id,
        close_reason=OrganizationOrchestratorSignalCloseReasonEnum(close_reason)
        if close_reason is not None
        else None,
        retry_after_ms=signal.retry_after_ms,
        closed_at_ms=signal.closed_at_ms,
    )
    return result


def _to_proceedings_dto(proceedings: OrchestratorProceedingsSchema) -> OrchestratorProceedingsDto:
    signal = proceedings.signal
    void_cause = proceedings.void_cause
    result = OrchestratorProceedingsDto(
        origin=OrganizationRecallOriginEnum(proceedings.origin),
        signal=to_orchestrator_signal_dto(signal=signal) if signal is not None else None,
        owner_grounds=proceedings.owner_grounds,
        phase=OrganizationRecallPhaseEnum(proceedings.phase),
        opinions_deadline_ms=proceedings.opinions_deadline_ms,
        ballots_deadline_ms=proceedings.ballots_deadline_ms,
        ballots_started_at_ms=proceedings.ballots_started_at_ms,
        void_cause=OrganizationRecallVoidCauseEnum(void_cause) if void_cause is not None else None,
    )
    return result


def to_orchestrator_motion_dto(
    motion: OrchestratorMotionSchema,
    *,
    organization_id: UUID,
    motion_id: UUID | None,
) -> OrchestratorMotionDto:
    """Fence one Orchestrator vote to its path Organization and, if given, its expected identity.

    Args:
        motion: Strictly validated Orchestrator vote.
        organization_id: Canonical Organization UUID from the public route.
        motion_id: Expected vote UUID, or None for a vote embedded in another read.
    Return:
        Immutable Orchestrator vote DTO.
    """
    if motion.organization_id != organization_id:
        raise ValueError("Orchestrator vote escaped its Organization")
    if motion_id is not None and motion.motion_id != motion_id:
        raise ValueError("Orchestrator vote read answered a different vote")
    outcome = motion.outcome
    void_reason = motion.void_reason
    tally = motion.tally
    result = OrchestratorMotionDto(
        motion_id=motion.motion_id,
        organization_id=motion.organization_id,
        seat_revision=motion.seat_revision,
        subject=to_named_actor_dto(actor=motion.subject),
        state=OrganizationMotionStateEnum(motion.state),
        opened_at_ms=motion.opened_at_ms,
        closed_at_ms=motion.closed_at_ms,
        electorate_count=motion.electorate_count,
        required_quorum=motion.required_quorum,
        minimum_yes=motion.minimum_yes,
        outcome=OrganizationOrchestratorMotionOutcomeEnum(outcome) if outcome is not None else None,
        void_reason=OrganizationOrchestratorVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        tally=to_tally_dto(tally=tally) if tally is not None else None,
        invalid_count=motion.invalid_count,
        electorate=tuple(
            OrchestratorElectorDto(
                elector=to_named_actor_dto(actor=item.elector),
                team_id=item.team_id,
                team_name=item.team_name,
                leadership_revision_at_open=item.leadership_revision_at_open,
                standing=OrganizationOrchestratorLeaderStandingEnum(item.standing),
                still_leader=item.still_leader,
            )
            for item in motion.electorate
        ),
        proceedings=_to_proceedings_dto(proceedings=motion.proceedings),
        opinions=tuple(to_opinion_dto(opinion=item) for item in motion.opinions),
        ballot_acts=tuple(to_ballot_act_dto(act=item) for item in motion.ballot_acts),
        exclusions=tuple(to_exclusion_dto(exclusion=item) for item in motion.exclusions),
        turns=tuple(to_turn_dto(turn=item) for item in motion.turns),
    )
    return result


def _to_member_dto(member: OrchestratorSelectionMemberSchema) -> OrchestratorSelectionMemberDto:
    disqualified = member.disqualified_reason
    fixed_role = member.fixed_role
    candidacy = member.candidacy
    pool = member.verifier_pool
    member_result = member.result
    result = OrchestratorSelectionMemberDto(
        leader=to_named_actor_dto(actor=member.leader),
        team_id=member.team_id,
        team_name=member.team_name,
        leadership_revision_at_open=member.leadership_revision_at_open,
        joined_at_ms=member.joined_at_ms,
        accepted_count=member.accepted_count,
        high_difficulty_accepted_count=member.high_difficulty_accepted_count,
        accepted_weight=member.accepted_weight,
        assigned_weight=member.assigned_weight,
        disqualified_reason=OrganizationOrchestratorDisqualifiedReasonEnum(disqualified)
        if disqualified is not None
        else None,
        eligibility=OrganizationOrchestratorMemberEligibilityEnum(member.eligibility),
        fixed_role=OrganizationOrchestratorFixedRoleEnum(fixed_role)
        if fixed_role is not None
        else None,
        candidacy=OrganizationOrchestratorCandidacyEnum(candidacy)
        if candidacy is not None
        else None,
        verifier_pool=OrganizationOrchestratorVerifierPoolEnum(pool) if pool is not None else None,
        may_verify=member.may_verify,
        result=OrganizationOrchestratorMemberResultEnum(member_result)
        if member_result is not None
        else None,
        rank=member.rank,
        tied=member.tied,
        selected=member.selected,
    )
    return result


def to_orchestrator_selection_dto(
    selection: OrchestratorSelectionSchema,
    *,
    organization_id: UUID,
    selection_id: UUID | None,
) -> OrchestratorSelectionDto:
    """Fence one selection round to its path Organization and, if given, its expected identity.

    Args:
        selection: Strictly validated Orchestrator selection round.
        organization_id: Canonical Organization UUID from the public route.
        selection_id: Expected selection UUID, or None for a round embedded in another read.
    Return:
        Immutable Orchestrator selection DTO.
    """
    if selection.organization_id != organization_id:
        raise ValueError("Orchestrator selection escaped its Organization")
    if selection_id is not None and selection.selection_id != selection_id:
        raise ValueError("Orchestrator selection read answered a different selection")
    outcome = selection.outcome
    not_selected_reason = selection.not_selected_reason
    void_reason = selection.void_reason
    verifier = selection.verifier
    selected = selection.selected
    result = OrchestratorSelectionDto(
        selection_id=selection.selection_id,
        organization_id=selection.organization_id,
        replacement_id=selection.replacement_id,
        seat_revision=selection.seat_revision,
        round=selection.round,
        state=OrganizationSuccessorSelectionStateEnum(selection.state),
        phase=OrganizationSuccessorSelectionPhaseEnum(selection.phase),
        verifier=to_named_actor_dto(actor=verifier) if verifier is not None else None,
        opened_at_ms=selection.opened_at_ms,
        statements_deadline_ms=selection.statements_deadline_ms,
        verification_deadline_ms=selection.verification_deadline_ms,
        verification_started_at_ms=selection.verification_started_at_ms,
        closed_at_ms=selection.closed_at_ms,
        outcome=OrganizationSuccessorSelectionOutcomeEnum(outcome) if outcome is not None else None,
        not_selected_reason=OrganizationOrchestratorNotSelectedReasonEnum(not_selected_reason)
        if not_selected_reason is not None
        else None,
        void_reason=OrganizationOrchestratorVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        selected=to_named_actor_dto(actor=selected) if selected is not None else None,
        counts_as_failed_round=selection.counts_as_failed_round,
        members=tuple(_to_member_dto(member=item) for item in selection.members),
        statements=tuple(to_statement_dto(statement=item) for item in selection.statements),
        turns=tuple(to_turn_dto(turn=item) for item in selection.turns),
    )
    return result


def _to_review_dto(
    review: OrchestratorReviewSchema, *, organization_id: UUID
) -> OrchestratorReviewDto:
    signal = review.signal
    prior_motion = review.prior_motion
    result = OrchestratorReviewDto(
        signal=to_orchestrator_signal_dto(signal=signal) if signal is not None else None,
        owner_grounds=review.owner_grounds,
        prior_motion=to_orchestrator_motion_dto(
            motion=prior_motion,
            organization_id=organization_id,
            motion_id=None,
        )
        if prior_motion is not None
        else None,
        prior_decision_id=review.prior_decision_id,
    )
    return result


def _to_appointment_dto(appointment: OrchestratorAppointmentSchema) -> OrchestratorAppointmentDto:
    result = OrchestratorAppointmentDto(
        selection_id=appointment.selection_id,
        candidates=tuple(
            OrchestratorAppointmentCandidateDto(
                member=_to_member_dto(member=item.member),
                statement=to_statement_dto(statement=item.statement),
            )
            for item in appointment.candidates
        ),
    )
    return result


def _to_stalled_dto(stalled: OrchestratorStalledSchema) -> OrchestratorStalledDto:
    result = OrchestratorStalledDto(
        failed_rounds=stalled.failed_rounds,
        last_selection_id=stalled.last_selection_id,
    )
    return result


def to_orchestrator_decision_dto(
    decision: OrchestratorDecisionSchema,
    *,
    organization_id: UUID,
    decision_id: UUID | None,
) -> OrchestratorDecisionDto:
    """Fence one Organization-level owner decision and the vote it embeds.

    Args:
        decision: Strictly validated owner decision.
        organization_id: Canonical Organization UUID from the public route.
        decision_id: Expected decision UUID, or None for a decision embedded in another read.
    Return:
        Immutable Organization-level owner decision DTO.
    """
    if decision_id is not None and decision.decision_id != decision_id:
        raise ValueError("Owner decision resolve answered a different decision")
    resolution = decision.resolution
    appointed = decision.appointed
    review = decision.review
    appointment = decision.appointment
    stalled = decision.stalled
    result = OrchestratorDecisionDto(
        decision_id=decision.decision_id,
        kind=OrganizationOrchestratorDecisionKindEnum(decision.kind),
        cause=OrganizationOrchestratorDecisionCauseEnum(decision.cause),
        state=OrganizationOwnerDecisionStateEnum(decision.state),
        seat_revision=decision.seat_revision,
        opened_at_ms=decision.opened_at_ms,
        closed_at_ms=decision.closed_at_ms,
        resolution=OrganizationOrchestratorResolutionEnum(resolution)
        if resolution is not None
        else None,
        appointed=to_named_actor_dto(actor=appointed) if appointed is not None else None,
        counts_as_retention=decision.counts_as_retention,
        allowed_resolutions=tuple(
            OrganizationOrchestratorResolutionEnum(item) for item in decision.allowed_resolutions
        ),
        review=_to_review_dto(review=review, organization_id=organization_id)
        if review is not None
        else None,
        appointment=_to_appointment_dto(appointment=appointment)
        if appointment is not None
        else None,
        stalled=_to_stalled_dto(stalled=stalled) if stalled is not None else None,
    )
    return result
