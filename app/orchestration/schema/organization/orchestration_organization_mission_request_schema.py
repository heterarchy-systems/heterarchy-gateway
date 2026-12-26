"""Strict request contracts for native Organization Mission commands (frozen slice-2 contract)."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.application.inner_dto.organization.organization_mission_command_inner_dto import (
    OrganizationMissionCandidateEvidenceRecordCommandDto,
    OrganizationMissionCandidateResponseRecordCommandDto,
    OrganizationMissionCloseCommandDto,
    OrganizationMissionCreateCommandDto,
    OrganizationMissionDispositionEvaluateCommandDto,
    OrganizationMissionDispositionReplanCommandDto,
    OrganizationMissionObligationInputDto,
    OrganizationMissionPlanPublishCommandDto,
    OrganizationMissionPlanStartCommandDto,
    OrganizationMissionSubmissionRecordCommandDto,
    OrganizationMissionVerdictRecordCommandDto,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_mission_types import (
    CandidateEvidenceKind,
    CandidateResponse,
    MissionAcceptanceCriteria,
    MissionCandidateIdList,
    MissionObligationStars,
    MissionPurpose,
    MissionText,
    MissionVerdict,
    NonNegativeMissionRevision,
    PositiveMissionRevision,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationCandidateEvidenceKindEnum,
    OrganizationCandidateResponseEnum,
    OrganizationMissionLimitEnum,
    OrganizationVerdictEnum,
)


class OrganizationMissionCreateRequest(StrictSchemaModel):
    """Open one Mission for a native Organization Team."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    mission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="missionId", description="Caller-chosen fresh Mission UUID."),
    ]
    purpose: Annotated[
        MissionPurpose,
        Field(description="Non-blank Mission purpose of 1..=1024 UTF-8 bytes."),
    ]

    def to_inner_dto(self) -> OrganizationMissionCreateCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Mission create command.
        """
        result = OrganizationMissionCreateCommandDto(
            request_id=self.request_id,
            mission_id=self.mission_id,
            purpose=self.purpose,
        )
        return result


class OrganizationMissionCloseRequest(StrictSchemaModel):
    """Close one Mission whose plan is absent or DRAFT, or whose Team is retired."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]

    def to_inner_dto(self) -> OrganizationMissionCloseCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Mission close command.
        """
        result = OrganizationMissionCloseCommandDto(request_id=self.request_id)
        return result


class OrganizationMissionObligationInputSchema(StrictSchemaModel):
    """One pre-declared personal obligation of a plan version."""

    obligation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="obligationId", description="Caller-chosen obligation UUID."),
    ]
    assignee_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="assigneeParticipationId", description="JOINED member participation UUID."),
    ]
    weight: Annotated[
        MissionObligationStars,
        Field(description="Difficulty of the obligation in stars, an exact integer of 1..=5."),
    ]
    acceptance_criteria: Annotated[
        MissionAcceptanceCriteria,
        Field(alias="acceptanceCriteria", description="Criteria of 1..=2048 UTF-8 bytes."),
    ]

    def to_inner_dto(self) -> OrganizationMissionObligationInputDto:
        """Convert the validated obligation into an immutable DTO.

        Args:
            None.
        Return:
            Immutable obligation input.
        """
        result = OrganizationMissionObligationInputDto(
            obligation_id=self.obligation_id,
            assignee_participation_id=self.assignee_participation_id,
            weight=self.weight,
            acceptance_criteria=self.acceptance_criteria,
        )
        return result


class OrganizationMissionPlanPublishRequest(StrictSchemaModel):
    """Publish the next immutable evaluation plan version (T0 is the server publish time)."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    plan_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="planId", description="Caller-chosen plan UUID."),
    ]
    expected_plan_revision: Annotated[
        NonNegativeMissionRevision,
        Field(alias="expectedPlanRevision", description="Expected head plan revision (0 = none)."),
    ]
    t1_submission_cutoff_ms: Annotated[
        TimestampMs,
        Field(alias="t1SubmissionCutoffMs", description="T1 submission cutoff in Unix ms."),
    ]
    t2_checkpoint_ms: Annotated[
        TimestampMs,
        Field(alias="t2CheckpointMs", description="T2 evaluation checkpoint in Unix ms."),
    ]
    candidate_participation_ids: Annotated[
        MissionCandidateIdList,
        Field(
            alias="candidateParticipationIds",
            description="Leadership candidates (0..=8); each must be an assignee.",
        ),
    ]
    obligations: Annotated[
        list[OrganizationMissionObligationInputSchema],
        Field(
            description="Pre-declared obligations (1..=32).",
            min_length=int(OrganizationMissionLimitEnum.MIN_OBLIGATIONS),
            max_length=int(OrganizationMissionLimitEnum.MAX_OBLIGATIONS),
        ),
    ]

    def to_inner_dto(self) -> OrganizationMissionPlanPublishCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable plan publish command.
        """
        result = OrganizationMissionPlanPublishCommandDto(
            request_id=self.request_id,
            plan_id=self.plan_id,
            expected_plan_revision=self.expected_plan_revision,
            t1_submission_cutoff_ms=self.t1_submission_cutoff_ms,
            t2_checkpoint_ms=self.t2_checkpoint_ms,
            candidate_participation_ids=tuple(self.candidate_participation_ids),
            obligations=tuple(item.to_inner_dto() for item in self.obligations),
        )
        return result


class OrganizationMissionPlanStartRequest(StrictSchemaModel):
    """Start the head plan version inside [T0, T1)."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_plan_revision: Annotated[
        PositiveMissionRevision,
        Field(alias="expectedPlanRevision", description="Expected head plan revision."),
    ]

    def to_inner_dto(self) -> OrganizationMissionPlanStartCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable plan start command.
        """
        result = OrganizationMissionPlanStartCommandDto(
            request_id=self.request_id,
            expected_plan_revision=self.expected_plan_revision,
        )
        return result


class OrganizationMissionSubmissionRecordRequest(StrictSchemaModel):
    """Record one submission against an obligation."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="submissionId", description="Caller-chosen submission UUID."),
    ]
    obligation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="obligationId", description="Obligation UUID."),
    ]
    summary: Annotated[
        MissionText, Field(description="Submission summary of 1..=1024 UTF-8 bytes.")
    ]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="dagRunId", description="Team-staffed DagRun reference, or null."),
    ]

    def to_inner_dto(self) -> OrganizationMissionSubmissionRecordCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable submission command.
        """
        result = OrganizationMissionSubmissionRecordCommandDto(
            request_id=self.request_id,
            submission_id=self.submission_id,
            obligation_id=self.obligation_id,
            summary=self.summary,
            dag_run_id=self.dag_run_id,
        )
        return result


class OrganizationMissionVerdictRecordRequest(StrictSchemaModel):
    """Record one independent verdict; submissionId is required exactly for ACCEPTED."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    verdict_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="verdictId", description="Caller-chosen verdict UUID."),
    ]
    obligation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="obligationId", description="Obligation UUID."),
    ]
    expected_verdict_sequence: Annotated[
        NonNegativeMissionRevision,
        Field(alias="expectedVerdictSequence", description="Expected current verdict sequence."),
    ]
    verdict: Annotated[MissionVerdict, Field(description="ACCEPTED or CONFIRMED_UNFULFILLED.")]
    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="submissionId", description="Cited on-time submission; null unless ACCEPTED."),
    ]
    verifier_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="verifierParticipationId", description="Verifier participation UUID."),
    ]
    rationale: Annotated[MissionText, Field(description="Rationale of 1..=1024 UTF-8 bytes.")]

    @model_validator(mode="after")
    def validate_cited_submission(self) -> Self:
        """Require submissionId exactly when the verdict is ACCEPTED.

        Args:
            None.
        Return:
            Validated verdict command.
        """
        accepted = self.verdict == OrganizationVerdictEnum.ACCEPTED
        if accepted != (self.submission_id is not None):
            raise ValueError("submissionId is required if and only if verdict is ACCEPTED")
        result = self
        return result

    def to_inner_dto(self) -> OrganizationMissionVerdictRecordCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable verdict command.
        """
        result = OrganizationMissionVerdictRecordCommandDto(
            request_id=self.request_id,
            verdict_id=self.verdict_id,
            obligation_id=self.obligation_id,
            expected_verdict_sequence=self.expected_verdict_sequence,
            verdict=OrganizationVerdictEnum(self.verdict),
            submission_id=self.submission_id,
            verifier_participation_id=self.verifier_participation_id,
            rationale=self.rationale,
        )
        return result


class OrganizationMissionCandidateResponseRecordRequest(StrictSchemaModel):
    """Record the latest response of one leadership candidate."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    response: Annotated[CandidateResponse, Field(description="ACCEPTED, DECLINED or UNAVAILABLE.")]

    def to_inner_dto(self) -> OrganizationMissionCandidateResponseRecordCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable candidate response command.
        """
        result = OrganizationMissionCandidateResponseRecordCommandDto(
            request_id=self.request_id,
            response=OrganizationCandidateResponseEnum(self.response),
        )
        return result


class OrganizationMissionCandidateEvidenceRecordRequest(StrictSchemaModel):
    """Append one evidence row for a leadership candidate."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    evidence_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="evidenceId", description="Caller-chosen evidence UUID."),
    ]
    kind: Annotated[CandidateEvidenceKind, Field(description="SUBSTANTIVE_WORK or QUALIFICATION.")]
    summary: Annotated[MissionText, Field(description="Evidence summary of 1..=1024 UTF-8 bytes.")]
    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="submissionId", description="Cited submission of the candidate, or null."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="dagRunId", description="Team-staffed DagRun reference, or null."),
    ]

    def to_inner_dto(self) -> OrganizationMissionCandidateEvidenceRecordCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable candidate evidence command.
        """
        result = OrganizationMissionCandidateEvidenceRecordCommandDto(
            request_id=self.request_id,
            evidence_id=self.evidence_id,
            kind=OrganizationCandidateEvidenceKindEnum(self.kind),
            summary=self.summary,
            submission_id=self.submission_id,
            dag_run_id=self.dag_run_id,
        )
        return result


class OrganizationMissionDispositionEvaluateRequest(StrictSchemaModel):
    """Evaluate the started plan at or after T2 (null and [] revalidation sets differ)."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    disposition_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="dispositionId", description="Caller-chosen disposition UUID."),
    ]
    expected_fact_revision: Annotated[
        PositiveMissionRevision,
        Field(alias="expectedFactRevision", description="Expected current fact revision."),
    ]
    expected_leadership_revision: Annotated[
        PositiveMissionRevision,
        Field(
            alias="expectedLeadershipRevision",
            description="Expected current Team leadership revision.",
        ),
    ]
    revalidated_eligible_candidate_ids: Annotated[
        MissionCandidateIdList | None,
        Field(
            alias="revalidatedEligibleCandidateIds",
            description="Explicit non-declined candidate set; null means not supplied.",
        ),
    ]

    def to_inner_dto(self) -> OrganizationMissionDispositionEvaluateCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable disposition evaluate command.
        """
        revalidated = (
            tuple(self.revalidated_eligible_candidate_ids)
            if self.revalidated_eligible_candidate_ids is not None
            else None
        )
        result = OrganizationMissionDispositionEvaluateCommandDto(
            request_id=self.request_id,
            disposition_id=self.disposition_id,
            expected_fact_revision=self.expected_fact_revision,
            expected_leadership_revision=self.expected_leadership_revision,
            revalidated_eligible_candidate_ids=revalidated,
        )
        return result


class OrganizationMissionDispositionReplanRequest(StrictSchemaModel):
    """Record a terminal REPLAN disposition at or after T2."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    disposition_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="dispositionId", description="Caller-chosen disposition UUID."),
    ]
    expected_fact_revision: Annotated[
        PositiveMissionRevision,
        Field(alias="expectedFactRevision", description="Expected current fact revision."),
    ]
    reason: Annotated[MissionText, Field(description="Replan reason of 1..=1024 UTF-8 bytes.")]

    def to_inner_dto(self) -> OrganizationMissionDispositionReplanCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable disposition replan command.
        """
        result = OrganizationMissionDispositionReplanCommandDto(
            request_id=self.request_id,
            disposition_id=self.disposition_id,
            expected_fact_revision=self.expected_fact_revision,
            reason=self.reason,
        )
        return result
