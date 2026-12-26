"""Source-preserving application for native Organization Team governance and succession."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationGovernanceAdvanceDto,
    OrganizationGovernanceAdvanceResponseDto,
    OrganizationGovernanceDecidedDto,
    OrganizationGovernanceMutationResponseDto,
    OrganizationGovernanceOpenedDto,
    OrganizationMotionBallotDto,
    OrganizationMotionDto,
    OrganizationMotionReadResponseDto,
    OrganizationMotionRosterEntryDto,
    OrganizationMotionSummaryDto,
    OrganizationMotionTallyDto,
    OrganizationOwnerDecisionDto,
    OrganizationSuccessorPolicyDto,
    OrganizationSuccessorSelectionSummaryDto,
    OrganizationSuccessorWaitingDto,
    OrganizationTeamGovernanceDto,
    OrganizationTeamGovernanceReadResponseDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_succession_inner_dto import (
    OrganizationOwnerDecisionResolveResponseDto,
    OrganizationSuccessorJudgmentDto,
    OrganizationSuccessorSelectionDto,
    OrganizationSuccessorSelectionMemberDto,
    OrganizationSuccessorSelectionReadResponseDto,
    OrganizationSuccessorStatementDto,
    OrganizationSuccessorStatementSectionsDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_succession_types import (
    OrganizationOwnerDecisionResolveResponseDict,
    OrganizationSuccessorSelectionReadResponseDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationGovernanceAdvanceResponseDict,
    OrganizationGovernanceMutationResponseDict,
    OrganizationMotionReadResponseDict,
    OrganizationTeamGovernanceReadResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_governance_recall_app import (
    to_actor_dto,
    to_ballot_act_dto,
    to_exclusion_dto,
    to_opinion_dto,
    to_proceedings_dto,
    to_review_dto,
    to_signal_dto,
    to_turn_dto,
)
from app.orchestration.application.organization.organization_mission_app import (
    to_leadership_dto,
)
from app.orchestration.schema.organization.orchestration_organization_governance_request_schema import (
    OrganizationGovernanceAdvanceRequest,
    OrganizationOwnerDecisionResolveRequest,
    OrganizationRecallOpenRequest,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceAdvanceResponse,
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationMotionSchema,
    OrganizationMotionSummarySchema,
    OrganizationMotionTallySchema,
    OrganizationOwnerDecisionSchema,
    OrganizationSuccessorPolicySchema,
    OrganizationSuccessorSelectionSummarySchema,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationOwnerDecisionResolveResponse,
    OrganizationSuccessorSelectionReadResponse,
    OrganizationSuccessorSelectionSchema,
    OrganizationSuccessorStatementSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationGovernanceDecidedKindEnum,
    OrganizationGovernanceDecidedOutcomeEnum,
    OrganizationGovernanceOpenedKindEnum,
    OrganizationMotionEligibilityEnum,
    OrganizationMotionKindEnum,
    OrganizationMotionOutcomeEnum,
    OrganizationMotionPositionEnum,
    OrganizationMotionStateEnum,
    OrganizationMotionVoidReasonEnum,
    OrganizationOwnerDecisionKindEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationOwnerResolutionEnum,
    OrganizationSuccessorCriterionEnum,
    OrganizationSuccessorDisqualifiedReasonEnum,
    OrganizationSuccessorJudgmentEnum,
    OrganizationSuccessorMemberStandingEnum,
    OrganizationSuccessorNotSelectedReasonEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
    OrganizationSuccessorSelectionPhaseEnum,
    OrganizationSuccessorSelectionStateEnum,
    OrganizationSuccessorSelectionVoidReasonEnum,
    OrganizationSuccessorStandingEnum,
    OrganizationSuccessorStatementInvalidReasonEnum,
    OrganizationSuccessorStatementStateEnum,
    OrganizationSuccessorWaitingReasonEnum,
)

_ORGANIZATIONS_PATH = "/internal/v1/organizations"
_MUTATION_RESULT_STATUSES = (status.HTTP_200_OK, status.HTTP_201_CREATED)


def _governance_path(*, organization_id: UUID, team_id: UUID) -> str:
    result = f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{team_id}/governance"
    return result


def _to_summary_dto(summary: OrganizationMotionSummarySchema) -> OrganizationMotionSummaryDto:
    outcome = summary.outcome
    void_reason = summary.void_reason
    result = OrganizationMotionSummaryDto(
        motion_id=summary.motion_id,
        kind=OrganizationMotionKindEnum(summary.kind),
        state=OrganizationMotionStateEnum(summary.state),
        outcome=OrganizationMotionOutcomeEnum(outcome) if outcome is not None else None,
        void_reason=OrganizationMotionVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        opened_at_ms=summary.opened_at_ms,
        deadline_at_ms=summary.deadline_at_ms,
        closed_at_ms=summary.closed_at_ms,
        lockout_until_ms=summary.lockout_until_ms,
    )
    return result


def to_tally_dto(tally: OrganizationMotionTallySchema) -> OrganizationMotionTallyDto:
    """Convert one validated closed tally of a Team or Organization vote.

    Args:
        tally: Strictly validated tally.
    Return:
        Immutable tally DTO.
    """
    result = OrganizationMotionTallyDto(
        yes_count=tally.yes_count,
        no_count=tally.no_count,
        abstain_count=tally.abstain_count,
        absent_count=tally.absent_count,
    )
    return result


def to_successor_policy_dto(
    policy: OrganizationSuccessorPolicySchema,
) -> OrganizationSuccessorPolicyDto:
    """Convert the validated successor qualification thresholds.

    Args:
        policy: Strictly validated successor policy.
    Return:
        Immutable successor policy DTO.
    """
    result = OrganizationSuccessorPolicyDto(
        min_accepted=policy.min_accepted,
        min_high_difficulty_accepted=policy.min_high_difficulty_accepted,
        high_difficulty_stars=policy.high_difficulty_stars,
        min_rate_percent=policy.min_rate_percent,
        max_stars=policy.max_stars,
        min_members_for_leader=policy.min_members_for_leader,
    )
    return result


def to_statement_dto(
    statement: OrganizationSuccessorStatementSchema,
) -> OrganizationSuccessorStatementDto:
    """Convert one validated candidate statement with its judgments.

    Args:
        statement: Strictly validated candidate statement.
    Return:
        Immutable statement DTO.
    """
    sections = statement.sections
    invalid_reason = statement.invalid_reason
    result = OrganizationSuccessorStatementDto(
        turn_id=statement.turn_id,
        candidate=to_actor_dto(actor=statement.candidate),
        state=OrganizationSuccessorStatementStateEnum(statement.state),
        invalid_reason=OrganizationSuccessorStatementInvalidReasonEnum(invalid_reason)
        if invalid_reason is not None
        else None,
        decline_reason=statement.decline_reason,
        sections=OrganizationSuccessorStatementSectionsDto(
            goal=sections.goal,
            plan=sections.plan,
            risks=sections.risks,
            handover=sections.handover,
            citations=tuple(sections.citations),
        )
        if sections is not None
        else None,
        recorded_at_ms=statement.recorded_at_ms,
        judgments=tuple(
            OrganizationSuccessorJudgmentDto(
                criterion=OrganizationSuccessorCriterionEnum(judgment.criterion),
                judgment=OrganizationSuccessorJudgmentEnum(judgment.judgment),
                evidence=judgment.evidence,
            )
            for judgment in statement.judgments
        ),
    )
    return result


def _to_motion_dto(
    motion: OrganizationMotionSchema,
    *,
    organization_id: UUID,
    team_id: UUID,
    motion_id: UUID,
) -> OrganizationMotionDto:
    """Fence one motion to its path Organization, Team and expected motion identity."""
    if motion.organization_id != organization_id:
        raise ValueError("Motion escaped its Organization")
    if motion.team_id != team_id:
        raise ValueError("Motion escaped its Team")
    if motion.motion_id != motion_id:
        raise ValueError("Governance command answered a different motion")
    outcome = motion.outcome
    void_reason = motion.void_reason
    tally = motion.tally
    proceedings = motion.proceedings
    result = OrganizationMotionDto(
        motion_id=motion.motion_id,
        organization_id=motion.organization_id,
        team_id=motion.team_id,
        kind=OrganizationMotionKindEnum(motion.kind),
        state=OrganizationMotionStateEnum(motion.state),
        revision=motion.revision,
        leadership_revision_at_open=motion.leadership_revision_at_open,
        leadership_revision_after=motion.leadership_revision_after,
        incumbent_participation_id=motion.incumbent_participation_id,
        incumbent_profile_id=motion.incumbent_profile_id,
        nominee_participation_id=motion.nominee_participation_id,
        nominee_profile_id=motion.nominee_profile_id,
        registered_member_count=motion.registered_member_count,
        incumbent_included=motion.incumbent_included,
        electorate_count=motion.electorate_count,
        required_quorum=motion.required_quorum,
        minimum_yes_votes=motion.minimum_yes_votes,
        opened_at_ms=motion.opened_at_ms,
        deadline_at_ms=motion.deadline_at_ms,
        closed_at_ms=motion.closed_at_ms,
        outcome=OrganizationMotionOutcomeEnum(outcome) if outcome is not None else None,
        void_reason=OrganizationMotionVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        lockout_until_ms=motion.lockout_until_ms,
        tally=to_tally_dto(tally=tally) if tally is not None else None,
        roster=tuple(
            OrganizationMotionRosterEntryDto(
                participation_id=item.participation_id,
                profile_id=item.profile_id,
                joined_at_ms=item.joined_at_ms,
                joined=item.joined,
                position=OrganizationMotionPositionEnum(item.position),
                eligibility=OrganizationMotionEligibilityEnum(item.eligibility),
                performance_disposition_id=item.performance_disposition_id,
                accepted_weight=item.accepted_weight,
                obligation_weight=item.obligation_weight,
            )
            for item in motion.roster
        ),
        ballots=tuple(
            OrganizationMotionBallotDto(
                voter_participation_id=item.voter_participation_id,
                voter_profile_id=item.voter_profile_id,
                sequence=item.sequence,
                choice=OrganizationBallotChoiceEnum(item.choice),
                recorded_at_ms=item.recorded_at_ms,
            )
            for item in motion.ballots
        ),
        proceedings=to_proceedings_dto(proceedings=proceedings)
        if proceedings is not None
        else None,
        opinions=tuple(to_opinion_dto(opinion=item) for item in motion.opinions),
        ballot_acts=tuple(to_ballot_act_dto(act=item) for item in motion.ballot_acts),
        exclusions=tuple(to_exclusion_dto(exclusion=item) for item in motion.exclusions),
        turns=tuple(to_turn_dto(turn=item) for item in motion.turns),
        invalid_count=motion.invalid_count,
    )
    return result


def _parse_governance_mutation(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
    motion_id: UUID,
) -> OrganizationGovernanceMutationResponseDict:
    schema = OrganizationGovernanceMutationResponse.model_validate(payload)
    result = OrganizationGovernanceMutationResponseDto(
        motion=_to_motion_dto(
            motion=schema.motion,
            organization_id=organization_id,
            team_id=team_id,
            motion_id=motion_id,
        ),
        leadership=to_leadership_dto(leadership=schema.leadership),
        replayed=schema.replayed,
    ).to_dict()
    return result


def _to_selection_summary_dto(
    summary: OrganizationSuccessorSelectionSummarySchema,
) -> OrganizationSuccessorSelectionSummaryDto:
    outcome = summary.outcome
    not_selected_reason = summary.not_selected_reason
    void_reason = summary.void_reason
    result = OrganizationSuccessorSelectionSummaryDto(
        selection_id=summary.selection_id,
        round=summary.round,
        state=OrganizationSuccessorSelectionStateEnum(summary.state),
        phase=OrganizationSuccessorSelectionPhaseEnum(summary.phase),
        outcome=OrganizationSuccessorSelectionOutcomeEnum(outcome) if outcome is not None else None,
        not_selected_reason=OrganizationSuccessorNotSelectedReasonEnum(not_selected_reason)
        if not_selected_reason is not None
        else None,
        void_reason=OrganizationSuccessorSelectionVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        selected_participation_id=summary.selected_participation_id,
        opened_at_ms=summary.opened_at_ms,
        statements_deadline_ms=summary.statements_deadline_ms,
        verification_deadline_ms=summary.verification_deadline_ms,
        closed_at_ms=summary.closed_at_ms,
    )
    return result


def to_owner_decision_dto(
    decision: OrganizationOwnerDecisionSchema,
) -> OrganizationOwnerDecisionDto:
    """Convert one validated Team owner decision into its immutable DTO.

    Args:
        decision: Strictly validated Team owner decision.
    Return:
        Immutable Team owner decision DTO.
    """
    resolution = decision.resolution
    result = OrganizationOwnerDecisionDto(
        decision_id=decision.decision_id,
        kind=OrganizationOwnerDecisionKindEnum(decision.kind),
        state=OrganizationOwnerDecisionStateEnum(decision.state),
        leadership_revision_at_open=decision.leadership_revision_at_open,
        opening_selection_id=decision.opening_selection_id,
        opened_at_ms=decision.opened_at_ms,
        resolution=OrganizationOwnerResolutionEnum(resolution) if resolution is not None else None,
        closed_at_ms=decision.closed_at_ms,
        allowed_resolutions=tuple(
            OrganizationOwnerResolutionEnum(item) for item in decision.allowed_resolutions
        ),
    )
    return result


def _to_governance_read_dto(
    schema: OrganizationTeamGovernanceReadResponse, *, team_id: UUID
) -> OrganizationTeamGovernanceReadResponseDto:
    """Fence one Team governance read to its path Team."""
    if schema.team_id != team_id:
        raise ValueError("Governance read answered a different Team")
    governance = schema.governance
    open_motion = governance.open_motion
    open_selection = governance.open_selection
    owner_decision = governance.owner_decision
    owner_review = governance.owner_review
    waiting = governance.successor_waiting
    result = OrganizationTeamGovernanceReadResponseDto(
        team_id=schema.team_id,
        leadership=to_leadership_dto(leadership=schema.leadership),
        governance=OrganizationTeamGovernanceDto(
            open_motion=_to_summary_dto(summary=open_motion) if open_motion is not None else None,
            recall_locked_until_ms=governance.recall_locked_until_ms,
            open_selection=_to_selection_summary_dto(summary=open_selection)
            if open_selection is not None
            else None,
            owner_decision=to_owner_decision_dto(decision=owner_decision)
            if owner_decision is not None
            else None,
            owner_review=to_review_dto(review=owner_review) if owner_review is not None else None,
            pending_signals=tuple(
                to_signal_dto(signal=item) for item in governance.pending_signals
            ),
            successor_standing=OrganizationSuccessorStandingEnum(governance.successor_standing),
            successor_waiting=OrganizationSuccessorWaitingDto(
                reason=OrganizationSuccessorWaitingReasonEnum(waiting.reason),
                reopen_at_ms=waiting.reopen_at_ms,
            )
            if waiting is not None
            else None,
            successor_policy=to_successor_policy_dto(policy=governance.successor_policy),
        ),
        motions=tuple(_to_summary_dto(summary=item) for item in schema.motions),
        selections=tuple(_to_selection_summary_dto(summary=item) for item in schema.selections),
    )
    return result


def _parse_governance_read(
    payload: JsonValue, *, team_id: UUID
) -> OrganizationTeamGovernanceReadResponseDict:
    schema = OrganizationTeamGovernanceReadResponse.model_validate(payload)
    result = _to_governance_read_dto(schema=schema, team_id=team_id).to_dict()
    return result


def _parse_motion_read(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
    motion_id: UUID,
) -> OrganizationMotionReadResponseDict:
    schema = OrganizationMotionReadResponse.model_validate(payload)
    result = OrganizationMotionReadResponseDto(
        motion=_to_motion_dto(
            motion=schema.motion,
            organization_id=organization_id,
            team_id=team_id,
            motion_id=motion_id,
        ),
    ).to_dict()
    return result


def _to_selection_dto(
    selection: OrganizationSuccessorSelectionSchema,
    *,
    organization_id: UUID,
    team_id: UUID,
    selection_id: UUID,
) -> OrganizationSuccessorSelectionDto:
    """Fence one selection to its path Organization, Team and selection identity."""
    if selection.organization_id != organization_id:
        raise ValueError("Successor selection escaped its Organization")
    if selection.team_id != team_id:
        raise ValueError("Successor selection escaped its Team")
    if selection.selection_id != selection_id:
        raise ValueError("Successor selection read answered a different selection")
    outcome = selection.outcome
    not_selected_reason = selection.not_selected_reason
    void_reason = selection.void_reason
    excluded = selection.excluded
    selected = selection.selected
    result = OrganizationSuccessorSelectionDto(
        selection_id=selection.selection_id,
        organization_id=selection.organization_id,
        team_id=selection.team_id,
        round=selection.round,
        state=OrganizationSuccessorSelectionStateEnum(selection.state),
        phase=OrganizationSuccessorSelectionPhaseEnum(selection.phase),
        leadership_revision_at_open=selection.leadership_revision_at_open,
        leadership_revision_after=selection.leadership_revision_after,
        excluded=to_actor_dto(actor=excluded) if excluded is not None else None,
        verifier=to_actor_dto(actor=selection.verifier),
        opened_at_ms=selection.opened_at_ms,
        statements_deadline_ms=selection.statements_deadline_ms,
        verification_deadline_ms=selection.verification_deadline_ms,
        verification_started_at_ms=selection.verification_started_at_ms,
        closed_at_ms=selection.closed_at_ms,
        outcome=OrganizationSuccessorSelectionOutcomeEnum(outcome) if outcome is not None else None,
        not_selected_reason=OrganizationSuccessorNotSelectedReasonEnum(not_selected_reason)
        if not_selected_reason is not None
        else None,
        void_reason=OrganizationSuccessorSelectionVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        selected=to_actor_dto(actor=selected) if selected is not None else None,
        members=tuple(
            OrganizationSuccessorSelectionMemberDto(
                participation_id=item.participation_id,
                profile_id=item.profile_id,
                joined_at_ms=item.joined_at_ms,
                accepted_count=item.accepted_count,
                high_difficulty_accepted_count=item.high_difficulty_accepted_count,
                accepted_weight=item.accepted_weight,
                assigned_weight=item.assigned_weight,
                disqualified_reason=OrganizationSuccessorDisqualifiedReasonEnum(
                    item.disqualified_reason
                )
                if item.disqualified_reason is not None
                else None,
                standing=OrganizationSuccessorMemberStandingEnum(item.standing)
                if item.standing is not None
                else None,
                tied=item.tied,
                selected=item.selected,
            )
            for item in selection.members
        ),
        statements=tuple(to_statement_dto(statement=item) for item in selection.statements),
        turns=tuple(to_turn_dto(turn=item) for item in selection.turns),
    )
    return result


def _parse_selection_read(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
    selection_id: UUID,
) -> OrganizationSuccessorSelectionReadResponseDict:
    schema = OrganizationSuccessorSelectionReadResponse.model_validate(payload)
    result = OrganizationSuccessorSelectionReadResponseDto(
        selection=_to_selection_dto(
            selection=schema.selection,
            organization_id=organization_id,
            team_id=team_id,
            selection_id=selection_id,
        ),
    ).to_dict()
    return result


def _parse_advance(
    payload: JsonValue, *, team_id: UUID, request_id: UUID
) -> OrganizationGovernanceAdvanceResponseDict:
    schema = OrganizationGovernanceAdvanceResponse.model_validate(payload)
    advance = schema.advance
    if advance.request_id != request_id:
        raise ValueError("Governance advance answered a different request")
    opened = advance.opened
    decided = advance.decided
    result = OrganizationGovernanceAdvanceResponseDto(
        advance=OrganizationGovernanceAdvanceDto(
            request_id=advance.request_id,
            leader_released=advance.leader_released,
            opened=OrganizationGovernanceOpenedDto(
                kind=OrganizationGovernanceOpenedKindEnum(opened.kind),
                id=opened.id,
            )
            if opened is not None
            else None,
            launched_turn_ids=tuple(advance.launched_turn_ids),
            skipped_turn_ids=tuple(advance.skipped_turn_ids),
            decided=OrganizationGovernanceDecidedDto(
                kind=OrganizationGovernanceDecidedKindEnum(decided.kind),
                outcome=OrganizationGovernanceDecidedOutcomeEnum(decided.outcome),
            )
            if decided is not None
            else None,
        ),
        governance=_to_governance_read_dto(schema=schema.governance, team_id=team_id),
    ).to_dict()
    return result


def _parse_owner_decision_resolve(
    payload: JsonValue, *, decision_id: UUID
) -> OrganizationOwnerDecisionResolveResponseDict:
    schema = OrganizationOwnerDecisionResolveResponse.model_validate(payload)
    if schema.decision.decision_id != decision_id:
        raise ValueError("Owner decision resolve answered a different decision")
    result = OrganizationOwnerDecisionResolveResponseDto(
        decision=to_owner_decision_dto(decision=schema.decision),
        replayed=schema.replayed,
    ).to_dict()
    return result


class OrganizationGovernanceApplication:
    """Forward native Organization Team governance reads and idempotent commands."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_governance(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationTeamGovernanceReadResponseDict]:
        """Read Team leadership, governance state and the newest motion summaries.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
        Return:
            Original source HTTP status and typed Team governance read or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_governance_path(organization_id=organization_id, team_id=team_id),
            parse_result=partial(_parse_governance_read, team_id=team_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_motion(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        motion_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationMotionReadResponseDict]:
        """Read one motion with its frozen roster, recall records and tally.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            motion_id: Canonical motion UUID from the public route.
        Return:
            Original source HTTP status and typed motion or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{governance_path}/motions/{motion_id}",
            parse_result=partial(
                _parse_motion_read,
                organization_id=organization_id,
                team_id=team_id,
                motion_id=motion_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def open_recall(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationRecallOpenRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Open (or replay) an owner-requested recall that the Team's agents decide.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated recall open command.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/recalls/open",
            parse_result=partial(
                _parse_governance_mutation,
                organization_id=organization_id,
                team_id=team_id,
                motion_id=request.motion_id,
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_successor_selection(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        selection_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationSuccessorSelectionReadResponseDict]:
        """Read one successor selection with its snapshot, statements, judgments and turns.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            selection_id: Canonical successor selection UUID from the public route.
        Return:
            Original source HTTP status and typed successor selection or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{governance_path}/successor-selections/{selection_id}",
            parse_result=partial(
                _parse_selection_read,
                organization_id=organization_id,
                team_id=team_id,
                selection_id=selection_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def advance_governance(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationGovernanceAdvanceRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceAdvanceResponseDict]:
        """Run the governance steps due for the Team and read its governance after.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated advance command.
        Return:
            Original source HTTP status and typed advance result or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/advance",
            parse_result=partial(_parse_advance, team_id=team_id, request_id=request.request_id),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def resolve_owner_decision(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        decision_id: UUID,
        request: OrganizationOwnerDecisionResolveRequest,
    ) -> OrchestrationOutcomeDto[OrganizationOwnerDecisionResolveResponseDict]:
        """Resolve (or replay resolving) one OPEN owner decision.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            decision_id: Canonical owner decision UUID from the public route.
            request: Strictly validated resolve command.
        Return:
            Original source HTTP status and typed owner decision or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/owner-decisions/{decision_id}/resolve",
            parse_result=partial(_parse_owner_decision_resolve, decision_id=decision_id),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result
