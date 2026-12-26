"""Immutable command DTOs for Native Organization Team Mission mutations."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.types.organization.organization_native_mission_types import (
    OrganizationMissionCandidateEvidenceRecordRequestDict,
    OrganizationMissionCandidateResponseRecordRequestDict,
    OrganizationMissionCloseRequestDict,
    OrganizationMissionCreateRequestDict,
    OrganizationMissionDispositionEvaluateRequestDict,
    OrganizationMissionDispositionReplanRequestDict,
    OrganizationMissionObligationInputDict,
    OrganizationMissionPlanPublishRequestDict,
    OrganizationMissionPlanStartRequestDict,
    OrganizationMissionSubmissionRecordRequestDict,
    OrganizationMissionVerdictRecordRequestDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_mission_types import (
    MissionObligationStars,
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
