"""Strict response contracts for Orchestration WorkCredit score snapshot routes."""

from typing import Annotated

from pydantic import Field

from app.orchestration.schema.types.orchestration_types import Int64, UInt64
from app.orchestration.schema.types.organization_types import (
    NonNegativeInt64,
    NonNilCanonicalOrganizationUUID,
    WorkCreditSubjectKind,
)
from app.shared.base_schema import StrictSchemaModel


class WorkCreditSubjectScoreSchema(StrictSchemaModel):
    """One subject's rolled-up WorkCredit score within the observation window."""

    kind: Annotated[
        WorkCreditSubjectKind,
        Field(description="Closed WorkCredit subject identity kind."),
    ]
    subject_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="subjectId", description="Subject UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="profileId", description="Optional linked Agent Profile UUID."),
    ]
    source_participant_count: Annotated[
        UInt64,
        Field(
            alias="sourceParticipantCount",
            description="Number of distinct source participants rolled into this subject.",
        ),
    ]
    total_credits: Annotated[
        Int64,
        Field(alias="totalCredits", description="Sum of WorkCredits earned in the window."),
    ]
    entry_count: Annotated[
        Int64,
        Field(alias="entryCount", description="Number of credit ledger entries for this subject."),
    ]


class WorkCreditScoreSnapshotResponse(StrictSchemaModel):
    """Workspace or Team WorkCredit score snapshot projected from the durable ledger."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Optional Team UUID for team-scoped snapshots."),
    ]
    window_ms: Annotated[
        NonNegativeInt64,
        Field(alias="windowMs", description="Observation rolling window duration in milliseconds."),
    ]
    per_subject: Annotated[
        list[WorkCreditSubjectScoreSchema],
        Field(alias="perSubject", description="Per-subject WorkCredit totals."),
    ]
    total_credits: Annotated[
        Int64,
        Field(alias="totalCredits", description="Total WorkCredits in the snapshot window."),
    ]
    subject_arithmetic_mean: Annotated[
        Int64,
        Field(
            alias="subjectArithmeticMean",
            description="Integer floor of the per-subject arithmetic mean.",
        ),
    ]
    subject_mean_remainder_numerator: Annotated[
        Int64,
        Field(
            alias="subjectMeanRemainderNumerator",
            description="Remainder numerator for exact rational mean comparison.",
        ),
    ]
    mean_subject_count: Annotated[
        Int64,
        Field(alias="meanSubjectCount", description="Denominator subject count for the mean."),
    ]
    subject_total_credits: Annotated[
        Int64,
        Field(
            alias="subjectTotalCredits",
            description="Attributed subject credit sum used for mean calculation.",
        ),
    ]
    unattributed_count: Annotated[
        Int64,
        Field(
            alias="unattributedCount",
            description="Count of credit entries without subject attribution.",
        ),
    ]
    fulfillment_completed: Annotated[
        Int64,
        Field(
            alias="fulfillmentCompleted",
            description="Count of evaluated assignments completed in the window.",
        ),
    ]
    fulfillment_evaluated: Annotated[
        Int64,
        Field(
            alias="fulfillmentEvaluated",
            description="Count of evaluated assignments in the window.",
        ),
    ]
