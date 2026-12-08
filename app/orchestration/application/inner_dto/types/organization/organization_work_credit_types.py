"""Closed wire dictionaries owned by WorkCredit score snapshot internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.orchestration_types import Int64, UInt64
from app.orchestration.schema.types.organization_types import NonNegativeInt64


class WorkCreditSubjectScoreDict(TypedDict, total=True, closed=True):
    """Complete camelCase per-subject WorkCredit score dictionary."""

    kind: str
    subjectId: str
    profileId: str | None
    sourceParticipantCount: UInt64
    totalCredits: Int64
    entryCount: Int64


class WorkCreditScoreSnapshotResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase WorkCredit score snapshot response dictionary."""

    workspaceId: str
    teamId: str | None
    windowMs: NonNegativeInt64
    perSubject: list[WorkCreditSubjectScoreDict]
    totalCredits: Int64
    subjectArithmeticMean: Int64
    subjectMeanRemainderNumerator: Int64
    meanSubjectCount: Int64
    subjectTotalCredits: Int64
    unattributedCount: Int64
    fulfillmentCompleted: Int64
    fulfillmentEvaluated: Int64
