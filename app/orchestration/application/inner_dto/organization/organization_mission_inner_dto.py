"""Immutable DTOs for native Organization Mission commands and projections."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationTeamLeadershipDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_mission_types import (
    OrganizationMissionCandidateDict,
    OrganizationMissionCandidateEvidenceDict,
    OrganizationMissionCandidateEvidenceRecordRequestDict,
    OrganizationMissionCandidateResponseRecordRequestDict,
    OrganizationMissionCloseRequestDict,
    OrganizationMissionCreateRequestDict,
    OrganizationMissionDict,
    OrganizationMissionDispositionDict,
    OrganizationMissionDispositionEvaluateRequestDict,
    OrganizationMissionDispositionMemberDict,
    OrganizationMissionDispositionReplanRequestDict,
    OrganizationMissionListResponseDict,
    OrganizationMissionMemberPerformanceDict,
    OrganizationMissionMutationResponseDict,
    OrganizationMissionObligationDict,
    OrganizationMissionObligationInputDict,
    OrganizationMissionPerformanceDict,
    OrganizationMissionPlanDict,
    OrganizationMissionPlanPublishRequestDict,
    OrganizationMissionPlanStartRequestDict,
    OrganizationMissionReadResponseDict,
    OrganizationMissionSubmissionDict,
    OrganizationMissionSubmissionRecordRequestDict,
    OrganizationMissionSummaryDict,
    OrganizationMissionVerdictDict,
    OrganizationMissionVerdictRecordRequestDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_mission_types import (
    MissionObligationStars,
    MissionObligationWeight,
    MissionWeightSum,
    NonNegativeMissionRevision,
    PositiveMissionRevision,
)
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
    OrganizationVerdictEnum,
)


def _optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


def _optional_label(
    value: OrganizationMissionCloseReasonEnum
    | OrganizationMissionPlanStateEnum
    | OrganizationDispositionKindEnum
    | OrganizationMeritOutcomeEnum
    | OrganizationMeritHoldReasonEnum
    | OrganizationMeritLeaderlessReasonEnum
    | OrganizationCandidateResponseEnum
    | OrganizationCandidateEffectiveResponseEnum
    | None,
) -> str | None:
    result = value.value if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCreateCommandDto:
    """Immutable Mission create command."""

    request_id: UUID
    mission_id: UUID
    purpose: str

    def to_dict(self) -> OrganizationMissionCreateRequestDict:
        """Serialize the create command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission create request dictionary.
        """
        result = OrganizationMissionCreateRequestDict(
            requestId=str(self.request_id),
            missionId=str(self.mission_id),
            purpose=self.purpose,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCloseCommandDto:
    """Immutable Mission close command."""

    request_id: UUID

    def to_dict(self) -> OrganizationMissionCloseRequestDict:
        """Serialize the close command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission close request dictionary.
        """
        result = OrganizationMissionCloseRequestDict(requestId=str(self.request_id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionObligationInputDto:
    """Immutable pre-declared obligation of one plan version."""

    obligation_id: UUID
    assignee_participation_id: UUID
    weight: MissionObligationStars
    acceptance_criteria: str

    def to_dict(self) -> OrganizationMissionObligationInputDict:
        """Serialize the obligation using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase obligation input dictionary.
        """
        result = OrganizationMissionObligationInputDict(
            obligationId=str(self.obligation_id),
            assigneeParticipationId=str(self.assignee_participation_id),
            weight=self.weight,
            acceptanceCriteria=self.acceptance_criteria,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionPlanPublishCommandDto:
    """Immutable evaluation plan publish command."""

    request_id: UUID
    plan_id: UUID
    expected_plan_revision: NonNegativeMissionRevision
    t1_submission_cutoff_ms: TimestampMs
    t2_checkpoint_ms: TimestampMs
    candidate_participation_ids: tuple[UUID, ...]
    obligations: tuple[OrganizationMissionObligationInputDto, ...]

    def to_dict(self) -> OrganizationMissionPlanPublishRequestDict:
        """Serialize the publish command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase plan publish request dictionary.
        """
        result = OrganizationMissionPlanPublishRequestDict(
            requestId=str(self.request_id),
            planId=str(self.plan_id),
            expectedPlanRevision=self.expected_plan_revision,
            t1SubmissionCutoffMs=self.t1_submission_cutoff_ms,
            t2CheckpointMs=self.t2_checkpoint_ms,
            candidateParticipationIds=[str(item) for item in self.candidate_participation_ids],
            obligations=[item.to_dict() for item in self.obligations],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionPlanStartCommandDto:
    """Immutable evaluation plan start command."""

    request_id: UUID
    expected_plan_revision: PositiveMissionRevision

    def to_dict(self) -> OrganizationMissionPlanStartRequestDict:
        """Serialize the start command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase plan start request dictionary.
        """
        result = OrganizationMissionPlanStartRequestDict(
            requestId=str(self.request_id),
            expectedPlanRevision=self.expected_plan_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionSubmissionRecordCommandDto:
    """Immutable obligation submission command."""

    request_id: UUID
    submission_id: UUID
    obligation_id: UUID
    summary: str
    dag_run_id: UUID | None

    def to_dict(self) -> OrganizationMissionSubmissionRecordRequestDict:
        """Serialize the submission command with an explicit nullable dagRunId.

        Args:
            None.
        Return:
            Complete camelCase submission request dictionary.
        """
        result = OrganizationMissionSubmissionRecordRequestDict(
            requestId=str(self.request_id),
            submissionId=str(self.submission_id),
            obligationId=str(self.obligation_id),
            summary=self.summary,
            dagRunId=_optional_uuid(value=self.dag_run_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionVerdictRecordCommandDto:
    """Immutable obligation verdict command."""

    request_id: UUID
    verdict_id: UUID
    obligation_id: UUID
    expected_verdict_sequence: NonNegativeMissionRevision
    verdict: OrganizationVerdictEnum
    submission_id: UUID | None
    verifier_participation_id: UUID
    rationale: str

    def to_dict(self) -> OrganizationMissionVerdictRecordRequestDict:
        """Serialize the verdict command with an explicit nullable submissionId.

        Args:
            None.
        Return:
            Complete camelCase verdict request dictionary.
        """
        result = OrganizationMissionVerdictRecordRequestDict(
            requestId=str(self.request_id),
            verdictId=str(self.verdict_id),
            obligationId=str(self.obligation_id),
            expectedVerdictSequence=self.expected_verdict_sequence,
            verdict=self.verdict.value,
            submissionId=_optional_uuid(value=self.submission_id),
            verifierParticipationId=str(self.verifier_participation_id),
            rationale=self.rationale,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCandidateResponseRecordCommandDto:
    """Immutable candidate response command."""

    request_id: UUID
    response: OrganizationCandidateResponseEnum

    def to_dict(self) -> OrganizationMissionCandidateResponseRecordRequestDict:
        """Serialize the candidate response command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase candidate response request dictionary.
        """
        result = OrganizationMissionCandidateResponseRecordRequestDict(
            requestId=str(self.request_id),
            response=self.response.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCandidateEvidenceRecordCommandDto:
    """Immutable candidate evidence command."""

    request_id: UUID
    evidence_id: UUID
    kind: OrganizationCandidateEvidenceKindEnum
    summary: str
    submission_id: UUID | None
    dag_run_id: UUID | None

    def to_dict(self) -> OrganizationMissionCandidateEvidenceRecordRequestDict:
        """Serialize the evidence command with explicit nullable references.

        Args:
            None.
        Return:
            Complete camelCase candidate evidence request dictionary.
        """
        result = OrganizationMissionCandidateEvidenceRecordRequestDict(
            requestId=str(self.request_id),
            evidenceId=str(self.evidence_id),
            kind=self.kind.value,
            summary=self.summary,
            submissionId=_optional_uuid(value=self.submission_id),
            dagRunId=_optional_uuid(value=self.dag_run_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionDispositionEvaluateCommandDto:
    """Immutable disposition evaluate command."""

    request_id: UUID
    disposition_id: UUID
    expected_fact_revision: PositiveMissionRevision
    expected_leadership_revision: PositiveMissionRevision
    revalidated_eligible_candidate_ids: tuple[UUID, ...] | None

    def to_dict(self) -> OrganizationMissionDispositionEvaluateRequestDict:
        """Serialize the evaluate command, keeping null distinct from an empty set.

        Args:
            None.
        Return:
            Complete camelCase disposition evaluate request dictionary.
        """
        revalidated = (
            [str(item) for item in self.revalidated_eligible_candidate_ids]
            if self.revalidated_eligible_candidate_ids is not None
            else None
        )
        result = OrganizationMissionDispositionEvaluateRequestDict(
            requestId=str(self.request_id),
            dispositionId=str(self.disposition_id),
            expectedFactRevision=self.expected_fact_revision,
            expectedLeadershipRevision=self.expected_leadership_revision,
            revalidatedEligibleCandidateIds=revalidated,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionDispositionReplanCommandDto:
    """Immutable disposition replan command."""

    request_id: UUID
    disposition_id: UUID
    expected_fact_revision: PositiveMissionRevision
    reason: str

    def to_dict(self) -> OrganizationMissionDispositionReplanRequestDict:
        """Serialize the replan command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase disposition replan request dictionary.
        """
        result = OrganizationMissionDispositionReplanRequestDict(
            requestId=str(self.request_id),
            dispositionId=str(self.disposition_id),
            expectedFactRevision=self.expected_fact_revision,
            reason=self.reason,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionSubmissionDto:
    """Immutable obligation submission record."""

    submission_id: UUID
    summary: str
    dag_run_id: UUID | None
    submitted_at_ms: TimestampMs
    late: bool

    def to_dict(self) -> OrganizationMissionSubmissionDict:
        """Serialize the submission using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase submission dictionary.
        """
        result = OrganizationMissionSubmissionDict(
            submissionId=str(self.submission_id),
            summary=self.summary,
            dagRunId=_optional_uuid(value=self.dag_run_id),
            submittedAtMs=self.submitted_at_ms,
            late=self.late,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionVerdictDto:
    """Immutable obligation verdict record."""

    verdict_id: UUID
    sequence: PositiveMissionRevision
    verdict: OrganizationVerdictEnum
    submission_id: UUID | None
    verifier_participation_id: UUID
    verifier_profile_id: UUID
    rationale: str
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationMissionVerdictDict:
        """Serialize the verdict using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase verdict dictionary.
        """
        result = OrganizationMissionVerdictDict(
            verdictId=str(self.verdict_id),
            sequence=self.sequence,
            verdict=self.verdict.value,
            submissionId=_optional_uuid(value=self.submission_id),
            verifierParticipationId=str(self.verifier_participation_id),
            verifierProfileId=str(self.verifier_profile_id),
            rationale=self.rationale,
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionObligationDto:
    """Immutable obligation with its submissions and verdict history."""

    obligation_id: UUID
    assignee_participation_id: UUID
    assignee_profile_id: UUID
    weight: MissionObligationWeight
    acceptance_criteria: str
    due_at_ms: TimestampMs
    status: OrganizationObligationStatusEnum
    verdict_sequence: NonNegativeMissionRevision
    submissions: tuple[OrganizationMissionSubmissionDto, ...]
    verdicts: tuple[OrganizationMissionVerdictDto, ...]

    def to_dict(self) -> OrganizationMissionObligationDict:
        """Serialize the obligation using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase obligation dictionary.
        """
        result = OrganizationMissionObligationDict(
            obligationId=str(self.obligation_id),
            assigneeParticipationId=str(self.assignee_participation_id),
            assigneeProfileId=str(self.assignee_profile_id),
            weight=self.weight,
            acceptanceCriteria=self.acceptance_criteria,
            dueAtMs=self.due_at_ms,
            status=self.status.value,
            verdictSequence=self.verdict_sequence,
            submissions=[item.to_dict() for item in self.submissions],
            verdicts=[item.to_dict() for item in self.verdicts],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCandidateEvidenceDto:
    """Immutable candidate evidence record."""

    evidence_id: UUID
    kind: OrganizationCandidateEvidenceKindEnum
    summary: str
    submission_id: UUID | None
    dag_run_id: UUID | None
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationMissionCandidateEvidenceDict:
        """Serialize the evidence using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase candidate evidence dictionary.
        """
        result = OrganizationMissionCandidateEvidenceDict(
            evidenceId=str(self.evidence_id),
            kind=self.kind.value,
            summary=self.summary,
            submissionId=_optional_uuid(value=self.submission_id),
            dagRunId=_optional_uuid(value=self.dag_run_id),
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionCandidateDto:
    """Immutable leadership candidate with responses and evidence."""

    participation_id: UUID
    profile_id: UUID
    joined: bool
    recorded_response: OrganizationCandidateResponseEnum | None
    effective_response: OrganizationCandidateEffectiveResponseEnum
    evidence: tuple[OrganizationMissionCandidateEvidenceDto, ...]

    def to_dict(self) -> OrganizationMissionCandidateDict:
        """Serialize the candidate using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase candidate dictionary.
        """
        result = OrganizationMissionCandidateDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
            joined=self.joined,
            recordedResponse=_optional_label(value=self.recorded_response),
            effectiveResponse=self.effective_response.value,
            evidence=[item.to_dict() for item in self.evidence],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionPerformanceDto:
    """Immutable exact performance weights of one member."""

    accepted_weight: MissionWeightSum
    obligation_weight: MissionWeightSum
    pending_weight: MissionWeightSum
    state: OrganizationPerformanceStateEnum

    def to_dict(self) -> OrganizationMissionPerformanceDict:
        """Serialize the performance using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase performance dictionary.
        """
        result = OrganizationMissionPerformanceDict(
            acceptedWeight=self.accepted_weight,
            obligationWeight=self.obligation_weight,
            pendingWeight=self.pending_weight,
            state=self.state.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionMemberPerformanceDto:
    """Immutable performance ledger row of one member."""

    participation_id: UUID
    profile_id: UUID
    joined: bool
    candidate: bool
    performance: OrganizationMissionPerformanceDto

    def to_dict(self) -> OrganizationMissionMemberPerformanceDict:
        """Serialize the ledger row using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase member performance dictionary.
        """
        result = OrganizationMissionMemberPerformanceDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
            joined=self.joined,
            candidate=self.candidate,
            performance=self.performance.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionDispositionMemberDto:
    """Immutable member snapshot recorded with one disposition."""

    participation_id: UUID
    candidate: bool
    effective_response: OrganizationCandidateEffectiveResponseEnum | None
    substantive_work_evidence_id: UUID | None
    qualification_evidence_id: UUID | None
    tied: bool
    performance: OrganizationMissionPerformanceDto

    def to_dict(self) -> OrganizationMissionDispositionMemberDict:
        """Serialize the member snapshot using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase disposition member dictionary.
        """
        result = OrganizationMissionDispositionMemberDict(
            participationId=str(self.participation_id),
            candidate=self.candidate,
            effectiveResponse=_optional_label(value=self.effective_response),
            substantiveWorkEvidenceId=_optional_uuid(value=self.substantive_work_evidence_id),
            qualificationEvidenceId=_optional_uuid(value=self.qualification_evidence_id),
            tied=self.tied,
            performance=self.performance.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionDispositionDto:
    """Immutable disposition of one started plan."""

    disposition_id: UUID
    sequence: PositiveMissionRevision
    kind: OrganizationDispositionKindEnum
    fact_revision: PositiveMissionRevision
    leadership_revision_before: PositiveMissionRevision
    leadership_revision_after: PositiveMissionRevision | None
    merit_outcome: OrganizationMeritOutcomeEnum | None
    selected_participation_id: UUID | None
    hold_reason: OrganizationMeritHoldReasonEnum | None
    hold_candidate_participation_id: UUID | None
    leaderless_reason: OrganizationMeritLeaderlessReasonEnum | None
    tied_candidate_participation_ids: tuple[UUID, ...]
    revalidated: bool
    reason: str | None
    members: tuple[OrganizationMissionDispositionMemberDto, ...]
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationMissionDispositionDict:
        """Serialize the disposition using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase disposition dictionary.
        """
        result = OrganizationMissionDispositionDict(
            dispositionId=str(self.disposition_id),
            sequence=self.sequence,
            kind=self.kind.value,
            factRevision=self.fact_revision,
            leadershipRevisionBefore=self.leadership_revision_before,
            leadershipRevisionAfter=self.leadership_revision_after,
            meritOutcome=_optional_label(value=self.merit_outcome),
            selectedParticipationId=_optional_uuid(value=self.selected_participation_id),
            holdReason=_optional_label(value=self.hold_reason),
            holdCandidateParticipationId=_optional_uuid(value=self.hold_candidate_participation_id),
            leaderlessReason=_optional_label(value=self.leaderless_reason),
            tiedCandidateParticipationIds=[
                str(item) for item in self.tied_candidate_participation_ids
            ],
            revalidated=self.revalidated,
            reason=self.reason,
            members=[item.to_dict() for item in self.members],
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionPlanDto:
    """Immutable evaluation plan with facts, ledger and dispositions."""

    plan_id: UUID
    state: OrganizationMissionPlanStateEnum
    revision: PositiveMissionRevision
    t0_commit_at_ms: TimestampMs
    t1_submission_cutoff_ms: TimestampMs
    t2_checkpoint_ms: TimestampMs
    started_at_ms: TimestampMs | None
    fact_revision: NonNegativeMissionRevision
    candidates: tuple[OrganizationMissionCandidateDto, ...]
    obligations: tuple[OrganizationMissionObligationDto, ...]
    ledger: tuple[OrganizationMissionMemberPerformanceDto, ...]
    dispositions: tuple[OrganizationMissionDispositionDto, ...]

    def to_dict(self) -> OrganizationMissionPlanDict:
        """Serialize the plan using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase plan dictionary.
        """
        result = OrganizationMissionPlanDict(
            planId=str(self.plan_id),
            state=self.state.value,
            revision=self.revision,
            t0CommitAtMs=self.t0_commit_at_ms,
            t1SubmissionCutoffMs=self.t1_submission_cutoff_ms,
            t2CheckpointMs=self.t2_checkpoint_ms,
            startedAtMs=self.started_at_ms,
            factRevision=self.fact_revision,
            candidates=[item.to_dict() for item in self.candidates],
            obligations=[item.to_dict() for item in self.obligations],
            ledger=[item.to_dict() for item in self.ledger],
            dispositions=[item.to_dict() for item in self.dispositions],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionDto:
    """Immutable native Organization Team Mission."""

    mission_id: UUID
    organization_id: UUID
    team_id: UUID
    purpose: str
    state: OrganizationMissionStateEnum
    close_reason: OrganizationMissionCloseReasonEnum | None
    revision: PositiveMissionRevision
    created_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    plan: OrganizationMissionPlanDto | None

    def to_dict(self) -> OrganizationMissionDict:
        """Serialize the Mission using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission dictionary.
        """
        result = OrganizationMissionDict(
            missionId=str(self.mission_id),
            organizationId=str(self.organization_id),
            teamId=str(self.team_id),
            purpose=self.purpose,
            state=self.state.value,
            closeReason=_optional_label(value=self.close_reason),
            revision=self.revision,
            createdAtMs=self.created_at_ms,
            closedAtMs=self.closed_at_ms,
            plan=self.plan.to_dict() if self.plan is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionSummaryDto:
    """Immutable Mission list row."""

    mission_id: UUID
    purpose: str
    state: OrganizationMissionStateEnum
    close_reason: OrganizationMissionCloseReasonEnum | None
    created_at_ms: TimestampMs
    closed_at_ms: TimestampMs | None
    plan_state: OrganizationMissionPlanStateEnum | None
    latest_disposition_kind: OrganizationDispositionKindEnum | None
    merit_outcome: OrganizationMeritOutcomeEnum | None

    def to_dict(self) -> OrganizationMissionSummaryDict:
        """Serialize the Mission row using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission summary dictionary.
        """
        result = OrganizationMissionSummaryDict(
            missionId=str(self.mission_id),
            purpose=self.purpose,
            state=self.state.value,
            closeReason=_optional_label(value=self.close_reason),
            createdAtMs=self.created_at_ms,
            closedAtMs=self.closed_at_ms,
            planState=_optional_label(value=self.plan_state),
            latestDispositionKind=_optional_label(value=self.latest_disposition_kind),
            meritOutcome=_optional_label(value=self.merit_outcome),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionMutationResponseDto:
    """Immutable Mission command result or idempotent replay."""

    mission: OrganizationMissionDto
    leadership: OrganizationTeamLeadershipDto
    replayed: bool

    def to_dict(self) -> OrganizationMissionMutationResponseDict:
        """Serialize the command result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission command response dictionary.
        """
        result = OrganizationMissionMutationResponseDict(
            mission=self.mission.to_dict(),
            leadership=self.leadership.to_dict(),
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionListResponseDto:
    """Immutable newest-first Team Mission list."""

    team_id: UUID
    leadership: OrganizationTeamLeadershipDto
    missions: tuple[OrganizationMissionSummaryDto, ...]

    def to_dict(self) -> OrganizationMissionListResponseDict:
        """Serialize the Mission list using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission list response dictionary.
        """
        result = OrganizationMissionListResponseDict(
            teamId=str(self.team_id),
            leadership=self.leadership.to_dict(),
            missions=[item.to_dict() for item in self.missions],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationMissionReadResponseDto:
    """Immutable single Mission read."""

    mission: OrganizationMissionDto

    def to_dict(self) -> OrganizationMissionReadResponseDict:
        """Serialize the Mission read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Mission read response dictionary.
        """
        result = OrganizationMissionReadResponseDict(mission=self.mission.to_dict())
        return result
