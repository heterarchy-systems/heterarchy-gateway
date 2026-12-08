"""Source-preserving application for native Organization Team governance (slice-3 v1.1)."""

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
    OrganizationTeamGovernanceDto,
    OrganizationTeamGovernanceReadResponseDto,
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
    OrganizationRecallOpenRequest,
    OrganizationSuccessorElectionOpenRequest,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationMotionSchema,
    OrganizationMotionSummarySchema,
    OrganizationTeamGovernanceReadResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationMotionEligibilityEnum,
    OrganizationMotionKindEnum,
    OrganizationMotionOutcomeEnum,
    OrganizationMotionPositionEnum,
    OrganizationMotionStateEnum,
    OrganizationMotionVoidReasonEnum,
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


def _parse_governance_read(
    payload: JsonValue, *, team_id: UUID
) -> OrganizationTeamGovernanceReadResponseDict:
    schema = OrganizationTeamGovernanceReadResponse.model_validate(payload)
    if schema.team_id != team_id:
        raise ValueError("Governance read answered a different Team")
    open_motion = schema.governance.open_motion
    result = OrganizationTeamGovernanceReadResponseDto(
        team_id=schema.team_id,
        leadership=to_leadership_dto(leadership=schema.leadership),
        governance=OrganizationTeamGovernanceDto(
            open_motion=_to_summary_dto(summary=open_motion) if open_motion is not None else None,
            recall_locked_until_ms=schema.governance.recall_locked_until_ms,
        ),
        motions=tuple(_to_summary_dto(summary=item) for item in schema.motions),
    ).to_dict()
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

    async def open_successor_election(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationSuccessorElectionOpenRequest,
    ) -> OrchestrationOutcomeDto[OrganizationGovernanceMutationResponseDict]:
        """Open (or replay) a single-nominee successor election.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated successor election open command.
        Return:
            Original source HTTP status and typed governance command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            motion_id=request.motion_id,
            suffix="successor-elections/open",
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
