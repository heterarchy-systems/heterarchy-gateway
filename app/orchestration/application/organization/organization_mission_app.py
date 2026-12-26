"""Source-preserving application for native Organization Mission contracts (frozen slice 2)."""

from collections.abc import Mapping
from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_mission_inner_dto import (
    OrganizationMissionCandidateDto,
    OrganizationMissionCandidateEvidenceDto,
    OrganizationMissionDispositionDto,
    OrganizationMissionDispositionMemberDto,
    OrganizationMissionDto,
    OrganizationMissionListResponseDto,
    OrganizationMissionMemberPerformanceDto,
    OrganizationMissionMutationResponseDto,
    OrganizationMissionObligationDto,
    OrganizationMissionPerformanceDto,
    OrganizationMissionPlanDto,
    OrganizationMissionReadResponseDto,
    OrganizationMissionSubmissionDto,
    OrganizationMissionSummaryDto,
    OrganizationMissionVerdictDto,
)
from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationTeamLeadershipDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_mission_types import (
    OrganizationMissionListResponseDict,
    OrganizationMissionMutationResponseDict,
    OrganizationMissionReadResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationTeamLeadershipSchema,
)
from app.orchestration.schema.organization.orchestration_organization_mission_request_schema import (
    OrganizationMissionCandidateEvidenceRecordRequest,
    OrganizationMissionCandidateResponseRecordRequest,
    OrganizationMissionCloseRequest,
    OrganizationMissionCreateRequest,
    OrganizationMissionDispositionEvaluateRequest,
    OrganizationMissionDispositionReplanRequest,
    OrganizationMissionPlanPublishRequest,
    OrganizationMissionPlanStartRequest,
    OrganizationMissionSubmissionRecordRequest,
    OrganizationMissionVerdictRecordRequest,
)
from app.orchestration.schema.organization.orchestration_organization_mission_schema import (
    OrganizationMissionCandidateSchema,
    OrganizationMissionDispositionSchema,
    OrganizationMissionListResponse,
    OrganizationMissionMutationResponse,
    OrganizationMissionObligationSchema,
    OrganizationMissionPerformanceSchema,
    OrganizationMissionPlanSchema,
    OrganizationMissionReadResponse,
    OrganizationMissionSchema,
    OrganizationMissionSummarySchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationCandidateEffectiveResponseEnum,
    OrganizationCandidateEvidenceKindEnum,
    OrganizationCandidateResponseEnum,
    OrganizationDispositionKindEnum,
    OrganizationMeritHoldReasonEnum,
    OrganizationMeritLeaderlessReasonEnum,
    OrganizationMeritOutcomeEnum,
    OrganizationMissionCloseReasonEnum,
    OrganizationMissionPlanStateEnum,
    OrganizationMissionStateEnum,
    OrganizationObligationStatusEnum,
    OrganizationPerformanceStateEnum,
    OrganizationTeamLeadershipBasisEnum,
    OrganizationTeamLeadershipStateEnum,
    OrganizationVerdictEnum,
)

_ORGANIZATIONS_PATH = "/internal/v1/organizations"
_MUTATION_RESULT_STATUSES = (status.HTTP_200_OK, status.HTTP_201_CREATED)


def _missions_path(*, organization_id: UUID, team_id: UUID) -> str:
    result = f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{team_id}/missions"
    return result


def to_leadership_dto(
    leadership: OrganizationTeamLeadershipSchema,
) -> OrganizationTeamLeadershipDto:
    """Convert a validated native Team leadership projection into its immutable DTO.

    Args:
        leadership: Strictly validated Team leadership projection.
    Return:
        Immutable Team leadership DTO.
    """
    result = OrganizationTeamLeadershipDto(
        state=OrganizationTeamLeadershipStateEnum(leadership.state),
        leader_participation_id=leadership.leader_participation_id,
        leader_profile_id=leadership.leader_profile_id,
        revision=leadership.revision,
        basis=OrganizationTeamLeadershipBasisEnum(leadership.basis),
        updated_at_ms=leadership.updated_at_ms,
    )
    return result


def _to_performance_dto(
    performance: OrganizationMissionPerformanceSchema,
) -> OrganizationMissionPerformanceDto:
    result = OrganizationMissionPerformanceDto(
        accepted_weight=performance.accepted_weight,
        obligation_weight=performance.obligation_weight,
        pending_weight=performance.pending_weight,
        state=OrganizationPerformanceStateEnum(performance.state),
    )
    return result


def _to_obligation_dto(
    obligation: OrganizationMissionObligationSchema,
) -> OrganizationMissionObligationDto:
    result = OrganizationMissionObligationDto(
        obligation_id=obligation.obligation_id,
        assignee_participation_id=obligation.assignee_participation_id,
        assignee_profile_id=obligation.assignee_profile_id,
        weight=obligation.weight,
        acceptance_criteria=obligation.acceptance_criteria,
        due_at_ms=obligation.due_at_ms,
        status=OrganizationObligationStatusEnum(obligation.status),
        verdict_sequence=obligation.verdict_sequence,
        submissions=tuple(
            OrganizationMissionSubmissionDto(
                submission_id=item.submission_id,
                summary=item.summary,
                dag_run_id=item.dag_run_id,
                submitted_at_ms=item.submitted_at_ms,
                late=item.late,
            )
            for item in obligation.submissions
        ),
        verdicts=tuple(
            OrganizationMissionVerdictDto(
                verdict_id=item.verdict_id,
                sequence=item.sequence,
                verdict=OrganizationVerdictEnum(item.verdict),
                submission_id=item.submission_id,
                verifier_participation_id=item.verifier_participation_id,
                verifier_profile_id=item.verifier_profile_id,
                rationale=item.rationale,
                recorded_at_ms=item.recorded_at_ms,
            )
            for item in obligation.verdicts
        ),
    )
    return result


def _to_candidate_dto(
    candidate: OrganizationMissionCandidateSchema,
) -> OrganizationMissionCandidateDto:
    recorded = candidate.recorded_response
    result = OrganizationMissionCandidateDto(
        participation_id=candidate.participation_id,
        profile_id=candidate.profile_id,
        joined=candidate.joined,
        recorded_response=OrganizationCandidateResponseEnum(recorded)
        if recorded is not None
        else None,
        effective_response=OrganizationCandidateEffectiveResponseEnum(candidate.effective_response),
        evidence=tuple(
            OrganizationMissionCandidateEvidenceDto(
                evidence_id=item.evidence_id,
                kind=OrganizationCandidateEvidenceKindEnum(item.kind),
                summary=item.summary,
                submission_id=item.submission_id,
                dag_run_id=item.dag_run_id,
                recorded_at_ms=item.recorded_at_ms,
            )
            for item in candidate.evidence
        ),
    )
    return result


def _to_disposition_dto(
    disposition: OrganizationMissionDispositionSchema,
) -> OrganizationMissionDispositionDto:
    merit_outcome = disposition.merit_outcome
    hold_reason = disposition.hold_reason
    leaderless_reason = disposition.leaderless_reason
    result = OrganizationMissionDispositionDto(
        disposition_id=disposition.disposition_id,
        sequence=disposition.sequence,
        kind=OrganizationDispositionKindEnum(disposition.kind),
        fact_revision=disposition.fact_revision,
        leadership_revision_before=disposition.leadership_revision_before,
        leadership_revision_after=disposition.leadership_revision_after,
        merit_outcome=OrganizationMeritOutcomeEnum(merit_outcome)
        if merit_outcome is not None
        else None,
        selected_participation_id=disposition.selected_participation_id,
        hold_reason=OrganizationMeritHoldReasonEnum(hold_reason)
        if hold_reason is not None
        else None,
        hold_candidate_participation_id=disposition.hold_candidate_participation_id,
        leaderless_reason=OrganizationMeritLeaderlessReasonEnum(leaderless_reason)
        if leaderless_reason is not None
        else None,
        tied_candidate_participation_ids=tuple(disposition.tied_candidate_participation_ids),
        revalidated=disposition.revalidated,
        reason=disposition.reason,
        members=tuple(
            OrganizationMissionDispositionMemberDto(
                participation_id=item.participation_id,
                candidate=item.candidate,
                effective_response=OrganizationCandidateEffectiveResponseEnum(
                    item.effective_response
                )
                if item.effective_response is not None
                else None,
                substantive_work_evidence_id=item.substantive_work_evidence_id,
                qualification_evidence_id=item.qualification_evidence_id,
                tied=item.tied,
                performance=_to_performance_dto(performance=item.performance),
            )
            for item in disposition.members
        ),
        recorded_at_ms=disposition.recorded_at_ms,
    )
    return result


def _to_plan_dto(plan: OrganizationMissionPlanSchema) -> OrganizationMissionPlanDto:
    result = OrganizationMissionPlanDto(
        plan_id=plan.plan_id,
        state=OrganizationMissionPlanStateEnum(plan.state),
        revision=plan.revision,
        t0_commit_at_ms=plan.t0_commit_at_ms,
        t1_submission_cutoff_ms=plan.t1_submission_cutoff_ms,
        t2_checkpoint_ms=plan.t2_checkpoint_ms,
        started_at_ms=plan.started_at_ms,
        fact_revision=plan.fact_revision,
        candidates=tuple(_to_candidate_dto(candidate=item) for item in plan.candidates),
        obligations=tuple(_to_obligation_dto(obligation=item) for item in plan.obligations),
        ledger=tuple(
            OrganizationMissionMemberPerformanceDto(
                participation_id=item.participation_id,
                profile_id=item.profile_id,
                joined=item.joined,
                candidate=item.candidate,
                performance=_to_performance_dto(performance=item.performance),
            )
            for item in plan.ledger
        ),
        dispositions=tuple(_to_disposition_dto(disposition=item) for item in plan.dispositions),
    )
    return result


def _to_mission_dto(
    mission: OrganizationMissionSchema,
    *,
    organization_id: UUID,
    team_id: UUID,
    mission_id: UUID,
) -> OrganizationMissionDto:
    """Fence one Mission to its path Organization, Team and expected Mission identity."""
    if mission.organization_id != organization_id:
        raise ValueError("Mission escaped its Organization")
    if mission.team_id != team_id:
        raise ValueError("Mission escaped its Team")
    if mission.mission_id != mission_id:
        raise ValueError("Mission command answered a different Mission")
    close_reason = mission.close_reason
    result = OrganizationMissionDto(
        mission_id=mission.mission_id,
        organization_id=mission.organization_id,
        team_id=mission.team_id,
        purpose=mission.purpose,
        state=OrganizationMissionStateEnum(mission.state),
        close_reason=OrganizationMissionCloseReasonEnum(close_reason)
        if close_reason is not None
        else None,
        revision=mission.revision,
        created_at_ms=mission.created_at_ms,
        closed_at_ms=mission.closed_at_ms,
        plan=_to_plan_dto(plan=mission.plan) if mission.plan is not None else None,
    )
    return result


def _to_summary_dto(summary: OrganizationMissionSummarySchema) -> OrganizationMissionSummaryDto:
    close_reason = summary.close_reason
    plan_state = summary.plan_state
    latest_kind = summary.latest_disposition_kind
    merit_outcome = summary.merit_outcome
    result = OrganizationMissionSummaryDto(
        mission_id=summary.mission_id,
        purpose=summary.purpose,
        state=OrganizationMissionStateEnum(summary.state),
        close_reason=OrganizationMissionCloseReasonEnum(close_reason)
        if close_reason is not None
        else None,
        created_at_ms=summary.created_at_ms,
        closed_at_ms=summary.closed_at_ms,
        plan_state=OrganizationMissionPlanStateEnum(plan_state) if plan_state is not None else None,
        latest_disposition_kind=OrganizationDispositionKindEnum(latest_kind)
        if latest_kind is not None
        else None,
        merit_outcome=OrganizationMeritOutcomeEnum(merit_outcome)
        if merit_outcome is not None
        else None,
    )
    return result


def _parse_mission_mutation(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
    mission_id: UUID,
) -> OrganizationMissionMutationResponseDict:
    schema = OrganizationMissionMutationResponse.model_validate(payload)
    result = OrganizationMissionMutationResponseDto(
        mission=_to_mission_dto(
            mission=schema.mission,
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
        ),
        leadership=to_leadership_dto(leadership=schema.leadership),
        replayed=schema.replayed,
    ).to_dict()
    return result


def _parse_mission_list(
    payload: JsonValue, *, team_id: UUID
) -> OrganizationMissionListResponseDict:
    schema = OrganizationMissionListResponse.model_validate(payload)
    if schema.team_id != team_id:
        raise ValueError("Mission list answered a different Team")
    result = OrganizationMissionListResponseDto(
        team_id=schema.team_id,
        leadership=to_leadership_dto(leadership=schema.leadership),
        missions=tuple(_to_summary_dto(summary=item) for item in schema.missions),
    ).to_dict()
    return result


def _parse_mission_read(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
    mission_id: UUID,
) -> OrganizationMissionReadResponseDict:
    schema = OrganizationMissionReadResponse.model_validate(payload)
    result = OrganizationMissionReadResponseDto(
        mission=_to_mission_dto(
            mission=schema.mission,
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
        ),
    ).to_dict()
    return result


class OrganizationMissionApplication:
    """Forward native Organization Team Mission reads and idempotent commands to Orchestration."""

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
        mission_id: UUID,
        suffix: str,
        body: Mapping[str, BodyValueT],
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Forward one Mission command and fence the answered Mission identity.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Mission identity the answer must carry.
            suffix: Command path below the Team missions collection.
            body: Complete camelCase command body.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        missions_path = _missions_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{missions_path}/{suffix}",
            parse_result=partial(
                _parse_mission_mutation,
                organization_id=organization_id,
                team_id=team_id,
                mission_id=mission_id,
            ),
            body=body,
            result_statuses=_MUTATION_RESULT_STATUSES,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def list_missions(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationMissionListResponseDict]:
        """List the newest Missions of one Team with its leadership state.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
        Return:
            Original source HTTP status and typed Mission list or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_missions_path(organization_id=organization_id, team_id=team_id),
            parse_result=partial(_parse_mission_list, team_id=team_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_mission(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationMissionReadResponseDict]:
        """Read one Mission with its plan, facts, ledger and dispositions.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
        Return:
            Original source HTTP status and typed Mission or backend error.
        """
        missions_path = _missions_path(organization_id=organization_id, team_id=team_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{missions_path}/{mission_id}",
            parse_result=partial(
                _parse_mission_read,
                organization_id=organization_id,
                team_id=team_id,
                mission_id=mission_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def create_mission(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationMissionCreateRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Open (or replay) one Mission for a Team.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated Mission create command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=request.mission_id,
            suffix="create",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def close_mission(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionCloseRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Close (or replay closing) one Mission.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated Mission close command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/close",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def publish_plan(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionPlanPublishRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Publish (or replay) the next evaluation plan version.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated plan publish command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/plan/publish",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def start_plan(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionPlanStartRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Start (or replay starting) the head evaluation plan version.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated plan start command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/plan/start",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def record_submission(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionSubmissionRecordRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Record (or replay) one obligation submission.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated submission command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/submissions/record",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def record_verdict(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionVerdictRecordRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Record (or replay) one independent obligation verdict.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated verdict command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/verdicts/record",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def record_candidate_response(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        participation_id: UUID,
        request: OrganizationMissionCandidateResponseRecordRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Record (or replay) one leadership candidate response.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            participation_id: Canonical candidate participation UUID from the public route.
            request: Strictly validated candidate response command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/candidates/{participation_id}/responses/record",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def record_candidate_evidence(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        participation_id: UUID,
        request: OrganizationMissionCandidateEvidenceRecordRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Append (or replay) one leadership candidate evidence row.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            participation_id: Canonical candidate participation UUID from the public route.
            request: Strictly validated candidate evidence command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/candidates/{participation_id}/evidence/record",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def evaluate_disposition(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionDispositionEvaluateRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Evaluate (or replay evaluating) the started plan at or after T2.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated disposition evaluate command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/dispositions/evaluate",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def replan_disposition(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        mission_id: UUID,
        request: OrganizationMissionDispositionReplanRequest,
    ) -> OrchestrationOutcomeDto[OrganizationMissionMutationResponseDict]:
        """Record (or replay) a terminal REPLAN disposition at or after T2.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            mission_id: Canonical Mission UUID from the public route.
            request: Strictly validated disposition replan command.
        Return:
            Original source HTTP status and typed Mission command result or backend error.
        """
        result = await self._command(
            organization_id=organization_id,
            team_id=team_id,
            mission_id=mission_id,
            suffix=f"{mission_id}/dispositions/replan",
            body=request.to_inner_dto().to_dict(),
        )
        return result
