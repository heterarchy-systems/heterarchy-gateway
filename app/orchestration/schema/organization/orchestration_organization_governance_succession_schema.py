"""Strict response contracts for the system-run successor selection of an Organization Team."""

from typing import Annotated

from pydantic import Field

from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationOwnerDecisionSchema,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnLabel,
    GovernanceTurnReleaseCount,
    GovernanceTurnState,
    GovernanceTurnSubjectKind,
    SelectionNotSelectedReason,
    SelectionOutcome,
    SelectionPhase,
    SelectionRound,
    SelectionState,
    SelectionVoidReason,
    SuccessorCriterion,
    SuccessorDisqualifiedReason,
    SuccessorJudgment,
    SuccessorMemberStanding,
    SuccessorStatementInvalidReason,
    SuccessorStatementState,
    SuccessorText,
    SuccessorWorkCount,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceLimitEnum,
)


class OrganizationGovernanceActorSchema(StrictSchemaModel):
    """A Team member taking part in a governance record."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Member participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Member Agent Profile UUID."),
    ]


class OrganizationSuccessorSelectionMemberSchema(StrictSchemaModel):
    """One member of the qualification snapshot frozen when the selection opened."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Member participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Member Agent Profile UUID."),
    ]
    joined_at_ms: Annotated[
        TimestampMs,
        Field(alias="joinedAtMs", description="Member join time in Unix milliseconds."),
    ]
    accepted_count: Annotated[
        SuccessorWorkCount,
        Field(alias="acceptedCount", description="Accepted obligations counted."),
    ]
    high_difficulty_accepted_count: Annotated[
        SuccessorWorkCount,
        Field(
            alias="highDifficultyAcceptedCount",
            description="Accepted obligations of high difficulty counted.",
        ),
    ]
    accepted_weight: Annotated[
        SuccessorWorkCount,
        Field(alias="acceptedWeight", description="Sum of accepted difficulty stars."),
    ]
    assigned_weight: Annotated[
        SuccessorWorkCount,
        Field(alias="assignedWeight", description="Sum of assigned difficulty stars."),
    ]
    disqualified_reason: Annotated[
        SuccessorDisqualifiedReason | None,
        Field(alias="disqualifiedReason", description="Why the member did not qualify, else null."),
    ]
    standing: Annotated[
        SuccessorMemberStanding | None,
        Field(description="Final standing set when the selection is decided, else null."),
    ]
    tied: Annotated[bool, Field(description="Whether the member ended in an exact tie.")]
    selected: Annotated[bool, Field(description="Whether the member was selected.")]


class OrganizationSuccessorStatementSectionsSchema(StrictSchemaModel):
    """The four sections and the citations of a candidate statement."""

    goal: Annotated[SuccessorText, Field(description="Goal section.")]
    plan: Annotated[SuccessorText, Field(description="Plan section.")]
    risks: Annotated[SuccessorText, Field(description="Risks section.")]
    handover: Annotated[SuccessorText, Field(description="Handover section.")]
    citations: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_STATEMENT_CITATIONS),
            description="Cited Mission and obligation UUIDs.",
        ),
    ]


class OrganizationSuccessorJudgmentSchema(StrictSchemaModel):
    """The verifier's judgment of one statement criterion."""

    criterion: Annotated[
        SuccessorCriterion,
        Field(description="GOAL, PLAN, RISKS or HANDOVER."),
    ]
    judgment: Annotated[SuccessorJudgment, Field(description="MET, UNMET or UNOBSERVED.")]
    evidence: Annotated[
        SuccessorText | None,
        Field(description="Evidence the verifier gave, if any."),
    ]


class OrganizationSuccessorStatementSchema(StrictSchemaModel):
    """One candidate statement recorded by a backend-driven statement turn."""

    turn_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="turnId", description="Statement turn UUID."),
    ]
    candidate: Annotated[
        OrganizationGovernanceActorSchema,
        Field(description="Member who made the statement."),
    ]
    state: Annotated[SuccessorStatementState, Field(description="VALID, DECLINED or INVALID.")]
    invalid_reason: Annotated[
        SuccessorStatementInvalidReason | None,
        Field(alias="invalidReason", description="Why the statement is INVALID, else null."),
    ]
    decline_reason: Annotated[
        SuccessorText | None,
        Field(alias="declineReason", description="Reason given by a declining member, else null."),
    ]
    sections: Annotated[
        OrganizationSuccessorStatementSectionsSchema | None,
        Field(description="Sections and citations of a VALID statement, else null."),
    ]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Record time in Unix milliseconds."),
    ]
    judgments: Annotated[
        list[OrganizationSuccessorJudgmentSchema],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_SUCCESSOR_CRITERIA),
            description="Empty until the verifier acts, then one per criterion.",
        ),
    ]


class OrganizationGovernanceTurnSchema(StrictSchemaModel):
    """One backend-driven agent turn of a successor selection."""

    turn_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="turnId", description="Governance turn UUID."),
    ]
    subject_kind: Annotated[
        GovernanceTurnSubjectKind,
        Field(alias="subjectKind", description="SUCCESSOR_STATEMENT or SUCCESSOR_VERDICT."),
    ]
    subject_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="subjectId",
            description="The selection for a statement turn, the statement turn for a verdict.",
        ),
    ]
    actor: Annotated[
        OrganizationGovernanceActorSchema,
        Field(description="Member whose agent runs the turn."),
    ]
    attempt: Annotated[GovernanceTurnAttempt, Field(description="Attempt number (1 or 2).")]
    state: Annotated[
        GovernanceTurnState,
        Field(
            description=(
                "PENDING, DISPATCHED, COMPLETED, MALFORMED, FAILED, SKIPPED, LOST or CANCELLED."
            ),
        ),
    ]
    engine: Annotated[
        GovernanceTurnLabel | None,
        Field(description="Engine that ran the turn, null before dispatch."),
    ]
    model: Annotated[
        GovernanceTurnLabel | None,
        Field(description="Model that ran the turn, if one was chosen."),
    ]
    run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="runId", description="Runner run UUID, null before dispatch."),
    ]
    failure_code: Annotated[
        GovernanceTurnLabel | None,
        Field(
            alias="failureCode",
            description="Failure code of a MALFORMED, FAILED or SKIPPED turn, else null.",
        ),
    ]
    release_count: Annotated[
        GovernanceTurnReleaseCount,
        Field(
            alias="releaseCount",
            description="Times the turn went back to PENDING because it could not start.",
        ),
    ]
    last_release_code: Annotated[
        GovernanceTurnLabel | None,
        Field(alias="lastReleaseCode", description="Code of the latest release, else null."),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Plan time in Unix milliseconds."),
    ]
    finished_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="finishedAtMs", description="Finish time, null while PENDING or DISPATCHED."),
    ]


class OrganizationSuccessorSelectionSchema(StrictSchemaModel):
    """One successor selection with its snapshot, statements, judgments and turns."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Successor selection UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Organization Team UUID."),
    ]
    round: Annotated[
        SelectionRound,
        Field(description="Selection round within one leadership revision (1-based)."),
    ]
    state: Annotated[SelectionState, Field(description="OPEN or CLOSED.")]
    phase: Annotated[SelectionPhase, Field(description="STATEMENTS or VERIFICATION.")]
    leadership_revision_at_open: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevisionAtOpen", description="Leadership revision at open."),
    ]
    leadership_revision_after: Annotated[
        PositiveOrganizationRevision | None,
        Field(
            alias="leadershipRevisionAfter",
            description="Leadership revision written by SELECTED, else null.",
        ),
    ]
    excluded: Annotated[
        OrganizationGovernanceActorSchema | None,
        Field(description="Recalled incumbent excluded from candidacy, if any."),
    ]
    verifier: Annotated[
        OrganizationGovernanceActorSchema,
        Field(description="Verifier frozen on the selection at open."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    statements_deadline_ms: Annotated[
        TimestampMs,
        Field(alias="statementsDeadlineMs", description="Statements phase deadline."),
    ]
    verification_deadline_ms: Annotated[
        TimestampMs,
        Field(alias="verificationDeadlineMs", description="Verification phase deadline."),
    ]
    verification_started_at_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="verificationStartedAtMs",
            description="Verification start time, null before verification.",
        ),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    outcome: Annotated[
        SelectionOutcome | None,
        Field(description="SELECTED, NOT_SELECTED or VOIDED; null while OPEN."),
    ]
    not_selected_reason: Annotated[
        SelectionNotSelectedReason | None,
        Field(alias="notSelectedReason", description="Set exactly when NOT_SELECTED."),
    ]
    void_reason: Annotated[
        SelectionVoidReason | None,
        Field(alias="voidReason", description="Set exactly when VOIDED."),
    ]
    selected: Annotated[
        OrganizationGovernanceActorSchema | None,
        Field(description="Selected member, if SELECTED."),
    ]
    members: Annotated[
        list[OrganizationSuccessorSelectionMemberSchema],
        Field(description="Member qualification snapshot frozen at open."),
    ]
    statements: Annotated[
        list[OrganizationSuccessorStatementSchema],
        Field(description="Recorded candidate statements."),
    ]
    turns: Annotated[
        list[OrganizationGovernanceTurnSchema],
        Field(description="Governance turns in plan order."),
    ]


class OrganizationSuccessorSelectionReadResponse(StrictSchemaModel):
    """One successor selection in full."""

    selection: Annotated[
        OrganizationSuccessorSelectionSchema,
        Field(description="Successor selection record."),
    ]


class OrganizationSuccessorAdvanceSchema(StrictSchemaModel):
    """What one advance of the successor selection driver did."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Request UUID echoed from the advance request."),
    ]
    opened_selection_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="openedSelectionId", description="Selection opened by this advance, if any."),
    ]
    launched_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="launchedTurnIds", description="Turns launched; they run asynchronously."),
    ]
    skipped_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="skippedTurnIds", description="Turns recorded SKIPPED by this advance."),
    ]
    decided_outcome: Annotated[
        SelectionOutcome | None,
        Field(alias="decidedOutcome", description="Outcome decided by this advance, if any."),
    ]


class OrganizationSuccessorAdvanceResponse(StrictSchemaModel):
    """Advance result with the Team governance read taken after the steps."""

    advance: Annotated[
        OrganizationSuccessorAdvanceSchema,
        Field(description="Steps this advance ran."),
    ]
    governance: Annotated[
        OrganizationTeamGovernanceReadResponse,
        Field(description="Team governance read after the steps."),
    ]


class OrganizationOwnerDecisionResolveResponse(StrictSchemaModel):
    """Owner decision after the resolve command (or its idempotent replay)."""

    decision: Annotated[
        OrganizationOwnerDecisionSchema,
        Field(description="Post-command owner decision."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]
