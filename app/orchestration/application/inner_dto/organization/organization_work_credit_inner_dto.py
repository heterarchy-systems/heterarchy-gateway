"""Immutable DTOs for Orchestration WorkCredit score snapshot reads."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.types.organization.organization_work_credit_types import (
    WorkCreditScoreSnapshotResponseDict,
    WorkCreditSubjectScoreDict,
)
from app.orchestration.schema.types.orchestration_types import Int64, UInt64
from app.orchestration.schema.types.organization_types import NonNegativeInt64
from app.shared.ingredient_element.orchestration.organization_enums import (
    WorkCreditSubjectKindEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkCreditSubjectScoreDto:
    """Immutable per-subject WorkCredit score projection."""

    kind: WorkCreditSubjectKindEnum
    subject_id: UUID
    profile_id: UUID | None
    source_participant_count: UInt64
    total_credits: Int64
    entry_count: Int64

    def to_dict(self) -> WorkCreditSubjectScoreDict:
        """Serialize one subject score using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase per-subject score dictionary.
        """
        profile_id = str(self.profile_id) if self.profile_id is not None else None
        result = WorkCreditSubjectScoreDict(
            kind=self.kind.value,
            subjectId=str(self.subject_id),
            profileId=profile_id,
            sourceParticipantCount=self.source_participant_count,
            totalCredits=self.total_credits,
            entryCount=self.entry_count,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkCreditScoreSnapshotDto:
    """Immutable Workspace or Team WorkCredit score snapshot."""

    workspace_id: UUID
    team_id: UUID | None
    window_ms: NonNegativeInt64
    per_subject: tuple[WorkCreditSubjectScoreDto, ...]
    total_credits: Int64
    subject_arithmetic_mean: Int64
    subject_mean_remainder_numerator: Int64
    mean_subject_count: Int64
    subject_total_credits: Int64
    unattributed_count: Int64
    fulfillment_completed: Int64
    fulfillment_evaluated: Int64

    def to_dict(self) -> WorkCreditScoreSnapshotResponseDict:
        """Serialize the WorkCredit snapshot using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase WorkCredit snapshot response dictionary.
        """
        team_id = str(self.team_id) if self.team_id is not None else None
        result = WorkCreditScoreSnapshotResponseDict(
            workspaceId=str(self.workspace_id),
            teamId=team_id,
            windowMs=self.window_ms,
            perSubject=[subject.to_dict() for subject in self.per_subject],
            totalCredits=self.total_credits,
            subjectArithmeticMean=self.subject_arithmetic_mean,
            subjectMeanRemainderNumerator=self.subject_mean_remainder_numerator,
            meanSubjectCount=self.mean_subject_count,
            subjectTotalCredits=self.subject_total_credits,
            unattributedCount=self.unattributed_count,
            fulfillmentCompleted=self.fulfillment_completed,
            fulfillmentEvaluated=self.fulfillment_evaluated,
        )
        return result
