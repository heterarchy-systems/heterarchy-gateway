"""Source-preserving application for Organization-level governance: replacing the Orchestrator."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceActorDto,
)
from app.orchestration.application.inner_dto.organization.organization_orchestrator_governance_inner_dto import (
    OrchestratorAdvanceDto,
    OrchestratorAdvanceResponseDto,
    OrchestratorDecidedDto,
    OrchestratorDecisionSummaryDto,
    OrchestratorGovernanceReadResponseDto,
    OrchestratorHistoryDto,
    OrchestratorLeaderDto,
    OrchestratorMotionSummaryDto,
    OrchestratorOpenedDto,
    OrchestratorPolicyDto,
    OrchestratorRecallOpenResponseDto,
    OrchestratorReplacementCloserDto,
    OrchestratorReplacementDto,
    OrchestratorRetentionDto,
    OrchestratorSeatDto,
    OrchestratorSeatedDto,
    OrchestratorSeatHistoryDto,
    OrchestratorSelectionSummaryDto,
)
from app.orchestration.application.inner_dto.organization.organization_orchestrator_record_inner_dto import (
    OrchestratorDecisionResolveResponseDto,
    OrchestratorMotionReadResponseDto,
    OrchestratorSelectionReadResponseDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_governance_types import (
    OrchestratorAdvanceResponseDict,
    OrchestratorGovernanceReadResponseDict,
    OrchestratorRecallOpenResponseDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_record_types import (
    OrchestratorDecisionResolveResponseDict,
    OrchestratorMotionReadResponseDict,
    OrchestratorSelectionReadResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_governance_app import (
    to_successor_policy_dto,
)
from app.orchestration.application.organization.organization_governance_recall_app import (
    to_named_actor_dto,
)
from app.orchestration.application.organization.organization_orchestrator_record_app import (
    to_orchestrator_decision_dto,
    to_orchestrator_motion_dto,
    to_orchestrator_selection_dto,
    to_orchestrator_signal_dto,
)
from app.orchestration.schema.organization.orchestration_organization_governance_request_schema import (
    OrganizationGovernanceAdvanceRequest,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_governance_schema import (
    OrchestratorAdvanceResponse,
    OrchestratorDecisionSummarySchema,
    OrchestratorGovernanceReadResponse,
    OrchestratorHistorySchema,
    OrchestratorLeaderSchema,
    OrchestratorMotionSummarySchema,
    OrchestratorPolicySchema,
    OrchestratorRecallOpenResponse,
    OrchestratorReplacementSchema,
    OrchestratorSeatSchema,
    OrchestratorSelectionSummarySchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_request_schema import (
    OrchestratorDecisionResolveRequest,
    OrchestratorRecallOpenRequest,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorDecisionResolveResponse,
    OrchestratorSelectionReadResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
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

_ORGANIZATIONS_PATH = "/internal/v1/organizations"


def _governance_path(*, organization_id: UUID) -> str:
    result = f"{_ORGANIZATIONS_PATH}/{organization_id}/governance"
    return result


def _to_seat_dto(seat: OrchestratorSeatSchema) -> OrchestratorSeatDto:
    retention = seat.retention
    result = OrchestratorSeatDto(
        actor=to_named_actor_dto(actor=seat.actor),
        seat_revision=seat.seat_revision,
        seated_at_ms=seat.seated_at_ms,
        standing=OrganizationOrchestratorSeatStandingEnum(seat.standing),
        retention=OrchestratorRetentionDto(
            source=OrganizationOrchestratorRetentionSourceEnum(retention.source),
            id=retention.id,
            at_ms=retention.at_ms,
        )
        if retention is not None
        else None,
        verifier_mistakes=seat.verifier_mistakes,
        verifier_baseline_ms=seat.verifier_baseline_ms,
    )
    return result


def _to_policy_dto(policy: OrchestratorPolicySchema) -> OrchestratorPolicyDto:
    result = OrchestratorPolicyDto(
        leader_count=policy.leader_count,
        counted_leader_count=policy.counted_leader_count,
        vote_possible=policy.vote_possible,
        required_quorum=policy.required_quorum,
        minimum_yes=policy.minimum_yes,
        opinions_window_ms=policy.opinions_window_ms,
        ballots_window_ms=policy.ballots_window_ms,
        verifier_mistakes_before_replacement=policy.verifier_mistakes_before_replacement,
        failed_rounds_before_owner=policy.failed_rounds_before_owner,
        successor_policy=to_successor_policy_dto(policy=policy.successor_policy),
    )
    return result


def _to_leader_dto(leader: OrchestratorLeaderSchema) -> OrchestratorLeaderDto:
    block = leader.candidate_block
    disqualified = leader.disqualified_reason
    result = OrchestratorLeaderDto(
        team_id=leader.team_id,
        team_name=leader.team_name,
        leader=to_named_actor_dto(actor=leader.leader),
        leadership_revision=leader.leadership_revision,
        standing=OrganizationOrchestratorLeaderStandingEnum(leader.standing),
        candidate_block=OrganizationOrchestratorCandidateBlockEnum(block)
        if block is not None
        else None,
        disqualified_reason=OrganizationOrchestratorDisqualifiedReasonEnum(disqualified)
        if disqualified is not None
        else None,
    )
    return result


def _to_replacement_dto(replacement: OrchestratorReplacementSchema) -> OrchestratorReplacementDto:
    closed_by = replacement.closed_by
    result = OrchestratorReplacementDto(
        replacement_id=replacement.replacement_id,
        seat_revision=replacement.seat_revision,
        state=OrganizationOrchestratorReplacementStateEnum(replacement.state),
        cause_kind=OrganizationOrchestratorReplacementCauseEnum(replacement.cause_kind),
        cause_id=replacement.cause_id,
        failed_rounds=replacement.failed_rounds,
        opened_at_ms=replacement.opened_at_ms,
        closed_at_ms=replacement.closed_at_ms,
        closed_by=OrchestratorReplacementCloserDto(
            kind=OrganizationOrchestratorReplacementCloserEnum(closed_by.kind),
            id=closed_by.id,
        )
        if closed_by is not None
        else None,
    )
    return result


def _to_motion_summary_dto(
    summary: OrchestratorMotionSummarySchema,
) -> OrchestratorMotionSummaryDto:
    outcome = summary.outcome
    void_reason = summary.void_reason
    result = OrchestratorMotionSummaryDto(
        motion_id=summary.motion_id,
        seat_revision=summary.seat_revision,
        origin=OrganizationRecallOriginEnum(summary.origin),
        outcome=OrganizationOrchestratorMotionOutcomeEnum(outcome) if outcome is not None else None,
        void_reason=OrganizationOrchestratorVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        opened_at_ms=summary.opened_at_ms,
        closed_at_ms=summary.closed_at_ms,
    )
    return result


def _to_selection_summary_dto(
    summary: OrchestratorSelectionSummarySchema,
) -> OrchestratorSelectionSummaryDto:
    outcome = summary.outcome
    not_selected_reason = summary.not_selected_reason
    void_reason = summary.void_reason
    result = OrchestratorSelectionSummaryDto(
        selection_id=summary.selection_id,
        replacement_id=summary.replacement_id,
        seat_revision=summary.seat_revision,
        round=summary.round,
        outcome=OrganizationSuccessorSelectionOutcomeEnum(outcome) if outcome is not None else None,
        not_selected_reason=OrganizationOrchestratorNotSelectedReasonEnum(not_selected_reason)
        if not_selected_reason is not None
        else None,
        void_reason=OrganizationOrchestratorVoidReasonEnum(void_reason)
        if void_reason is not None
        else None,
        selected_participation_id=summary.selected_participation_id,
        counts_as_failed_round=summary.counts_as_failed_round,
        opened_at_ms=summary.opened_at_ms,
        closed_at_ms=summary.closed_at_ms,
    )
    return result


def _to_decision_summary_dto(
    summary: OrchestratorDecisionSummarySchema,
) -> OrchestratorDecisionSummaryDto:
    resolution = summary.resolution
    result = OrchestratorDecisionSummaryDto(
        decision_id=summary.decision_id,
        kind=OrganizationOrchestratorDecisionKindEnum(summary.kind),
        cause=OrganizationOrchestratorDecisionCauseEnum(summary.cause),
        state=OrganizationOwnerDecisionStateEnum(summary.state),
        resolution=OrganizationOrchestratorResolutionEnum(resolution)
        if resolution is not None
        else None,
        counts_as_retention=summary.counts_as_retention,
        opened_at_ms=summary.opened_at_ms,
        closed_at_ms=summary.closed_at_ms,
    )
    return result


def _to_history_dto(history: OrchestratorHistorySchema) -> OrchestratorHistoryDto:
    result = OrchestratorHistoryDto(
        seats=tuple(
            OrchestratorSeatHistoryDto(
                seat_revision=item.seat_revision,
                actor=to_named_actor_dto(actor=item.actor),
                seated_at_ms=item.seated_at_ms,
                ended_at_ms=item.ended_at_ms,
                basis=OrganizationOrchestratorSeatBasisEnum(item.basis),
                basis_ref=item.basis_ref,
            )
            for item in history.seats
        ),
        motions=tuple(_to_motion_summary_dto(summary=item) for item in history.motions),
        selections=tuple(_to_selection_summary_dto(summary=item) for item in history.selections),
        decisions=tuple(_to_decision_summary_dto(summary=item) for item in history.decisions),
    )
    return result


def _to_governance_read_dto(
    schema: OrchestratorGovernanceReadResponse, *, organization_id: UUID
) -> OrchestratorGovernanceReadResponseDto:
    """Fence one Organization-level governance read and its open records to the path Organization."""
    if schema.organization_id != organization_id:
        raise ValueError("Organization governance read answered a different Organization")
    replacement = schema.replacement
    motion = schema.motion
    selection = schema.selection
    decision = schema.owner_decision
    result = OrchestratorGovernanceReadResponseDto(
        organization_id=schema.organization_id,
        orchestrator=_to_seat_dto(seat=schema.orchestrator),
        policy=_to_policy_dto(policy=schema.policy),
        leaders=tuple(_to_leader_dto(leader=item) for item in schema.leaders),
        pending_signals=tuple(
            to_orchestrator_signal_dto(signal=item) for item in schema.pending_signals
        ),
        replacement=_to_replacement_dto(replacement=replacement)
        if replacement is not None
        else None,
        motion=to_orchestrator_motion_dto(
            motion=motion,
            organization_id=organization_id,
            motion_id=None,
        )
        if motion is not None
        else None,
        selection=to_orchestrator_selection_dto(
            selection=selection,
            organization_id=organization_id,
            selection_id=None,
        )
        if selection is not None
        else None,
        owner_decision=to_orchestrator_decision_dto(
            decision=decision,
            organization_id=organization_id,
            decision_id=None,
        )
        if decision is not None
        else None,
        history=_to_history_dto(history=schema.history),
    )
    return result


def _parse_governance_read(
    payload: JsonValue, *, organization_id: UUID
) -> OrchestratorGovernanceReadResponseDict:
    schema = OrchestratorGovernanceReadResponse.model_validate(payload)
    result = _to_governance_read_dto(schema=schema, organization_id=organization_id).to_dict()
    return result


def _parse_motion_read(
    payload: JsonValue, *, organization_id: UUID, motion_id: UUID
) -> OrchestratorMotionReadResponseDict:
    schema = OrchestratorMotionReadResponse.model_validate(payload)
    result = OrchestratorMotionReadResponseDto(
        motion=to_orchestrator_motion_dto(
            motion=schema.motion,
            organization_id=organization_id,
            motion_id=motion_id,
        ),
    ).to_dict()
    return result


def _parse_selection_read(
    payload: JsonValue, *, organization_id: UUID, selection_id: UUID
) -> OrchestratorSelectionReadResponseDict:
    schema = OrchestratorSelectionReadResponse.model_validate(payload)
    result = OrchestratorSelectionReadResponseDto(
        selection=to_orchestrator_selection_dto(
            selection=schema.selection,
            organization_id=organization_id,
            selection_id=selection_id,
        ),
    ).to_dict()
    return result


def _parse_recall_open(
    payload: JsonValue, *, organization_id: UUID
) -> OrchestratorRecallOpenResponseDict:
    schema = OrchestratorRecallOpenResponse.model_validate(payload)
    result = OrchestratorRecallOpenResponseDto(
        opened=OrchestratorOpenedDto(
            kind=OrganizationOrchestratorRecallOpenedKindEnum(schema.opened.kind),
            id=schema.opened.id,
        ),
        governance=_to_governance_read_dto(
            schema=schema.governance,
            organization_id=organization_id,
        ),
        replayed=schema.replayed,
    ).to_dict()
    return result


def _parse_advance(
    payload: JsonValue, *, organization_id: UUID, request_id: UUID
) -> OrchestratorAdvanceResponseDict:
    schema = OrchestratorAdvanceResponse.model_validate(payload)
    advance = schema.advance
    if advance.request_id != request_id:
        raise ValueError("Organization governance advance answered a different request")
    opened = advance.opened
    decided = advance.decided
    seated = advance.seated
    result = OrchestratorAdvanceResponseDto(
        advance=OrchestratorAdvanceDto(
            request_id=advance.request_id,
            opened=OrchestratorOpenedDto(
                kind=OrganizationOrchestratorOpenedKindEnum(opened.kind),
                id=opened.id,
            )
            if opened is not None
            else None,
            launched_turn_ids=tuple(advance.launched_turn_ids),
            skipped_turn_ids=tuple(advance.skipped_turn_ids),
            decided=OrchestratorDecidedDto(
                kind=OrganizationOrchestratorDecidedKindEnum(decided.kind),
                id=decided.id,
                outcome=OrganizationOrchestratorDecidedOutcomeEnum(decided.outcome),
            )
            if decided is not None
            else None,
            seated=OrchestratorSeatedDto(
                seat_revision=seated.seat_revision,
                actor=OrganizationGovernanceActorDto(
                    participation_id=seated.actor.participation_id,
                    profile_id=seated.actor.profile_id,
                ),
            )
            if seated is not None
            else None,
        ),
        governance=_to_governance_read_dto(
            schema=schema.governance,
            organization_id=organization_id,
        ),
    ).to_dict()
    return result


def _parse_decision_resolve(
    payload: JsonValue, *, organization_id: UUID, decision_id: UUID
) -> OrchestratorDecisionResolveResponseDict:
    schema = OrchestratorDecisionResolveResponse.model_validate(payload)
    result = OrchestratorDecisionResolveResponseDto(
        decision=to_orchestrator_decision_dto(
            decision=schema.decision,
            organization_id=organization_id,
            decision_id=decision_id,
        ),
        replayed=schema.replayed,
    ).to_dict()
    return result


class OrchestratorGovernanceApplication:
    """Forward Organization-level governance reads and idempotent commands."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_governance(
        self, *, organization_id: UUID
    ) -> OrchestrationOutcomeDto[OrchestratorGovernanceReadResponseDict]:
        """Read the Orchestrator seat, the leaders, what is open and the history.

        Args:
            organization_id: Canonical Organization UUID from the public route.
        Return:
            Original source HTTP status and typed governance read or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_governance_path(organization_id=organization_id),
            parse_result=partial(_parse_governance_read, organization_id=organization_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_motion(
        self, *, organization_id: UUID, motion_id: UUID
    ) -> OrchestrationOutcomeDto[OrchestratorMotionReadResponseDict]:
        """Read one Orchestrator vote with every opinion and ballot act.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            motion_id: Canonical vote UUID from the public route.
        Return:
            Original source HTTP status and typed vote or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{governance_path}/motions/{motion_id}",
            parse_result=partial(
                _parse_motion_read,
                organization_id=organization_id,
                motion_id=motion_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_selection(
        self, *, organization_id: UUID, selection_id: UUID
    ) -> OrchestrationOutcomeDto[OrchestratorSelectionReadResponseDict]:
        """Read one Orchestrator selection round with members, statements and turns.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            selection_id: Canonical selection UUID from the public route.
        Return:
            Original source HTTP status and typed selection round or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{governance_path}/selections/{selection_id}",
            parse_result=partial(
                _parse_selection_read,
                organization_id=organization_id,
                selection_id=selection_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def open_recall(
        self, *, organization_id: UUID, request: OrchestratorRecallOpenRequest
    ) -> OrchestrationOutcomeDto[OrchestratorRecallOpenResponseDict]:
        """Open (or replay) the owner's request to replace the Orchestrator.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            request: Strictly validated recall open command.
        Return:
            Original source HTTP status and typed open result or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/orchestrator-recall/open",
            parse_result=partial(_parse_recall_open, organization_id=organization_id),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_201_CREATED,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def advance_governance(
        self, *, organization_id: UUID, request: OrganizationGovernanceAdvanceRequest
    ) -> OrchestrationOutcomeDto[OrchestratorAdvanceResponseDict]:
        """Run the Organization-level governance steps that are due and read governance after.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            request: Strictly validated advance command.
        Return:
            Original source HTTP status and typed advance result or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/advance",
            parse_result=partial(
                _parse_advance,
                organization_id=organization_id,
                request_id=request.request_id,
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def resolve_decision(
        self,
        *,
        organization_id: UUID,
        decision_id: UUID,
        request: OrchestratorDecisionResolveRequest,
    ) -> OrchestrationOutcomeDto[OrchestratorDecisionResolveResponseDict]:
        """Resolve (or replay resolving) one OPEN Organization-level owner decision.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            decision_id: Canonical owner decision UUID from the public route.
            request: Strictly validated resolve command.
        Return:
            Original source HTTP status and typed owner decision or backend error.
        """
        governance_path = _governance_path(organization_id=organization_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{governance_path}/owner-decisions/{decision_id}/resolve",
            parse_result=partial(
                _parse_decision_resolve,
                organization_id=organization_id,
                decision_id=decision_id,
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result
