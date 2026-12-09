"""Source-preserving application for native Organization Team governance and succession."""

from collections.abc import Mapping
from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationGovernanceMutationResponseDto,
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
    OrganizationGovernanceActorDto,
    OrganizationGovernanceTurnDto,
    OrganizationOwnerDecisionResolveResponseDto,
    OrganizationSuccessorAdvanceDto,
    OrganizationSuccessorAdvanceResponseDto,
    OrganizationSuccessorJudgmentDto,
    OrganizationSuccessorSelectionDto,
    OrganizationSuccessorSelectionMemberDto,
    OrganizationSuccessorSelectionReadResponseDto,
    OrganizationSuccessorStatementDto,
    OrganizationSuccessorStatementSectionsDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_succession_types import (
    OrganizationOwnerDecisionResolveResponseDict,
    OrganizationSuccessorAdvanceResponseDict,
    OrganizationSuccessorSelectionReadResponseDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationGovernanceMutationResponseDict,
    OrganizationMotionReadResponseDict,
    OrganizationTeamGovernanceReadResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_mission_app import (
    to_leadership_dto,
)
from app.orchestration.schema.organization.orchestration_organization_governance_request_schema import (
    OrganizationMotionBallotRecordRequest,
    OrganizationMotionCloseRequest,
    OrganizationOwnerDecisionResolveRequest,
    OrganizationRecallOpenRequest,
    OrganizationSuccessorAdvanceRequest,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationMotionSchema,
    OrganizationMotionSummarySchema,
    OrganizationOwnerDecisionSchema,
    OrganizationSuccessorSelectionSummarySchema,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationGovernanceActorSchema,
    OrganizationOwnerDecisionResolveResponse,
    OrganizationSuccessorAdvanceResponse,
    OrganizationSuccessorSelectionReadResponse,
    OrganizationSuccessorSelectionSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationGovernanceTurnStateEnum,
    OrganizationGovernanceTurnSubjectKindEnum,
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
        tally=OrganizationMotionTallyDto(
            yes_count=tally.yes_count,
            no_count=tally.no_count,
            abstain_count=tally.abstain_count,
            absent_count=tally.absent_count,
        )
        if tally is not None
        else None,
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


def _to_owner_decision_dto(
    decision: OrganizationOwnerDecisionSchema,
) -> OrganizationOwnerDecisionDto:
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
    waiting = governance.successor_waiting
    policy = governance.successor_policy
    result = OrganizationTeamGovernanceReadResponseDto(
        team_id=schema.team_id,
        leadership=to_leadership_dto(leadership=schema.leadership),
        governance=OrganizationTeamGovernanceDto(
            open_motion=_to_summary_dto(summary=open_motion) if open_motion is not None else None,
            recall_locked_until_ms=governance.recall_locked_until_ms,
            open_selection=_to_selection_summary_dto(summary=open_selection)
            if open_selection is not None
            else None,
            owner_decision=_to_owner_decision_dto(decision=owner_decision)
            if owner_decision is not None
            else None,
            successor_standing=OrganizationSuccessorStandingEnum(governance.successor_standing),
            successor_waiting=OrganizationSuccessorWaitingDto(
                reason=OrganizationSuccessorWaitingReasonEnum(waiting.reason),
                reopen_at_ms=waiting.reopen_at_ms,
            )
            if waiting is not None
            else None,
            successor_policy=OrganizationSuccessorPolicyDto(
                min_accepted=policy.min_accepted,
                min_high_difficulty_accepted=policy.min_high_difficulty_accepted,
                high_difficulty_stars=policy.high_difficulty_stars,
                min_rate_percent=policy.min_rate_percent,
                max_stars=policy.max_stars,
            ),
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


def _to_actor_dto(actor: OrganizationGovernanceActorSchema) -> OrganizationGovernanceActorDto:
    result = OrganizationGovernanceActorDto(
        participation_id=actor.participation_id,
        profile_id=actor.profile_id,
    )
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
        excluded=_to_actor_dto(actor=excluded) if excluded is not None else None,
        verifier=_to_actor_dto(actor=selection.verifier),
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
        selected=_to_actor_dto(actor=selected) if selected is not None else None,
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
        statements=tuple(
            OrganizationSuccessorStatementDto(
                turn_id=item.turn_id,
                candidate=_to_actor_dto(actor=item.candidate),
                state=OrganizationSuccessorStatementStateEnum(item.state),
                invalid_reason=OrganizationSuccessorStatementInvalidReasonEnum(item.invalid_reason)
                if item.invalid_reason is not None
                else None,
                decline_reason=item.decline_reason,
                sections=OrganizationSuccessorStatementSectionsDto(
                    goal=item.sections.goal,
                    plan=item.sections.plan,
                    risks=item.sections.risks,
                    handover=item.sections.handover,
                    citations=tuple(item.sections.citations),
                )
                if item.sections is not None
                else None,
                recorded_at_ms=item.recorded_at_ms,
                judgments=tuple(
                    OrganizationSuccessorJudgmentDto(
                        criterion=OrganizationSuccessorCriterionEnum(judgment.criterion),
                        judgment=OrganizationSuccessorJudgmentEnum(judgment.judgment),
                        evidence=judgment.evidence,
                    )
                    for judgment in item.judgments
                ),
            )
            for item in selection.statements
        ),
        turns=tuple(
            OrganizationGovernanceTurnDto(
                turn_id=item.turn_id,
                subject_kind=OrganizationGovernanceTurnSubjectKindEnum(item.subject_kind),
                subject_id=item.subject_id,
                actor=_to_actor_dto(actor=item.actor),
                attempt=item.attempt,
                state=OrganizationGovernanceTurnStateEnum(item.state),
                engine=item.engine,
                model=item.model,
                run_id=item.run_id,
                failure_code=item.failure_code,
                release_count=item.release_count,
                last_release_code=item.last_release_code,
                created_at_ms=item.created_at_ms,
                finished_at_ms=item.finished_at_ms,
            )
            for item in selection.turns
        ),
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
) -> OrganizationSuccessorAdvanceResponseDict:
    schema = OrganizationSuccessorAdvanceResponse.model_validate(payload)
    advance = schema.advance
    if advance.request_id != request_id:
        raise ValueError("Successor advance answered a different request")
    decided_outcome = advance.decided_outcome
    result = OrganizationSuccessorAdvanceResponseDto(
        advance=OrganizationSuccessorAdvanceDto(
            request_id=advance.request_id,
            opened_selection_id=advance.opened_selection_id,
            launched_turn_ids=tuple(advance.launched_turn_ids),
            skipped_turn_ids=tuple(advance.skipped_turn_ids),
            decided_outcome=OrganizationSuccessorSelectionOutcomeEnum(decided_outcome)
            if decided_outcome is not None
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
        decision=_to_owner_decision_dto(decision=schema.decision),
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

    async def _command[BodyValueT](
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        motion_id: UUID,
        suffix: str,
        body: Mapping[str, BodyValueT],
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Forward one governance command and fence the answered motion identity.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            motion_id: Motion identity the answer must carry.
            suffix: Command path below the Team governance resource.
            body: Complete camelCase command body.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/{suffix}",
            parse_result=partial(
                _parse_governance_mutation,
                organization_id=organization_id,
                team_id=team_id,
                motion_id=motion_id,
            ),
            body=body,
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result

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
        )
        return result

    async def fetch_motion(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        motion_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationMotionReadResponseDict]:
        """Read one motion with its frozen roster, ballots and tally.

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
        )
        return result

    async def open_recall(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationRecallOpenRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Open (or replay) a recall motion against the current Team Leader.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated recall open command.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            motion_id=request.motion_id,
            suffix="recalls/open",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def record_ballot(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        motion_id: UUID,
        request: OrganizationMotionBallotRecordRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Record (or replay) one immutable ballot.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            motion_id: Canonical motion UUID from the public route.
            request: Strictly validated ballot record command.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            motion_id=motion_id,
            suffix=f"motions/{motion_id}/ballots/record",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def close_motion(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        motion_id: UUID,
        request: OrganizationMotionCloseRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Close (or replay closing) one motion, voiding it when moot.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            motion_id: Canonical motion UUID from the public route.
            request: Strictly validated motion close command.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            motion_id=motion_id,
            suffix=f"motions/{motion_id}/close",
            body=request.to_inner_dto().to_dict(),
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
        )
        return result

    async def advance_successor_selection(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationSuccessorAdvanceRequest,
    ) -> OrchestrationOutcomeDto[OrganizationSuccessorAdvanceResponseDict]:
        """Run the successor selection steps due for the Team and read its governance after.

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
            path=f"{governance_path}/successor-selections/advance",
            parse_result=partial(_parse_advance, team_id=team_id, request_id=request.request_id),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_200_OK,),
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
        )
        return result
