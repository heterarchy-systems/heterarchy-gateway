"""Strict response contracts for agent-run recall records and the governance actors and turns.

Actors and turns are shared by recalls and successor selections; this module sits below both.
"""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnLabel,
    GovernanceTurnReleaseCount,
    GovernanceTurnState,
    GovernanceTurnSubjectKind,
    RecallActKind,
    RecallExclusionReason,
    RecallFactCount,
    RecallInvalidCode,
    RecallOrigin,
    RecallPhase,
    RecallReviewCause,
    RecallSignalCloseReason,
    RecallSignalKind,
    RecallSignalState,
    RecallText,
    RecallVoidCause,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationRecallOriginEnum,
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


class OrganizationGovernanceNamedActorSchema(StrictSchemaModel):
    """A member named on a recall record, kept readable after the member left the Team."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Member participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Member Agent Profile UUID."),
    ]
    display_name: Annotated[
        str | None,
        Field(
            alias="displayName",
            description="Profile display name, null when it cannot be resolved.",
        ),
    ]


class OrganizationGovernanceTurnSchema(StrictSchemaModel):
    """One backend-driven agent turn of a successor selection or a recall."""

    turn_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="turnId", description="Governance turn UUID."),
    ]
    subject_kind: Annotated[
        GovernanceTurnSubjectKind,
        Field(
            alias="subjectKind",
            description=(
                "SUCCESSOR_STATEMENT, SUCCESSOR_VERDICT, RECALL_OPINION, RECALL_BALLOT, "
                "ORCHESTRATOR_OPINION, ORCHESTRATOR_BALLOT, ORCHESTRATOR_STATEMENT or "
                "ORCHESTRATOR_VERDICT."
            ),
        ),
    ]
    subject_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="subjectId",
            description=(
                "The selection for a statement turn, the statement turn for a verdict, "
                "the vote for an opinion or ballot turn."
            ),
        ),
    ]
    actor: Annotated[
        OrganizationGovernanceActorSchema,
        Field(description="Member whose agent runs the turn."),
    ]
    attempt: Annotated[GovernanceTurnAttempt, Field(description="Attempt number (1-based).")]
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


class OrganizationRecallSignalFactsSchema(StrictSchemaModel):
    """Facts of a POOR_MISSION_RESULT signal: the Mission result that raised it."""

    mission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="missionId", description="Mission whose result is the grounds."),
    ]
    disposition_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="dispositionId", description="DECIDED disposition of that Mission."),
    ]
    plan_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="planId", description="Mission plan UUID."),
    ]
    plan_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="planRevision", description="Plan revision the disposition evaluated."),
    ]
    accepted_stars: Annotated[
        RecallFactCount,
        Field(alias="acceptedStars", description="Difficulty stars of accepted obligations."),
    ]
    total_stars: Annotated[
        RecallFactCount,
        Field(alias="totalStars", description="Difficulty stars of all obligations."),
    ]
    obligations: Annotated[RecallFactCount, Field(description="Obligations in the plan.")]
    plan_started_at_ms: Annotated[
        TimestampMs,
        Field(alias="planStartedAtMs", description="Plan start time in Unix milliseconds."),
    ]
    decided_at_ms: Annotated[
        TimestampMs,
        Field(alias="decidedAtMs", description="Disposition decision time in Unix milliseconds."),
    ]


class OrganizationRecallSignalSchema(StrictSchemaModel):
    """One fact-based signal that the Team Leader should face a recall."""

    signal_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="signalId", description="Recall signal UUID."),
    ]
    kind: Annotated[RecallSignalKind, Field(description="POOR_MISSION_RESULT.")]
    grounds_key: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="groundsKey", description="Mission whose result is the grounds."),
    ]
    leader_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="leaderParticipationId", description="Leader the signal concerns."),
    ]
    leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevision", description="Leadership revision it concerns."),
    ]
    facts: Annotated[
        OrganizationRecallSignalFactsSchema,
        Field(description="Typed facts of the signal kind."),
    ]
    detected_at_ms: Annotated[
        TimestampMs,
        Field(alias="detectedAtMs", description="Detection time in Unix milliseconds."),
    ]
    state: Annotated[
        RecallSignalState,
        Field(description="PENDING, OPENED, ESCALATED, COVERED or DISMISSED."),
    ]
    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="motionId", description="Latest recall the signal opened, if any."),
    ]
    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="decisionId", description="Owner decision it was escalated to, if any."),
    ]
    close_reason: Annotated[
        RecallSignalCloseReason | None,
        Field(alias="closeReason", description="Why the signal closed, else null."),
    ]
    retry_after_ms: Annotated[
        TimestampMs | None,
        Field(alias="retryAfterMs", description="Earliest retry after a voided recall, if any."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while not closed."),
    ]


class OrganizationRecallProceedingsSchema(StrictSchemaModel):
    """How an agent-driven recall runs: origin and grounds, phase and real deadlines."""

    origin: Annotated[RecallOrigin, Field(description="SIGNAL or OWNER_REQUEST.")]
    signal: Annotated[
        OrganizationRecallSignalSchema | None,
        Field(description="The signal of a SIGNAL recall with its facts, else null."),
    ]
    owner_grounds: Annotated[
        RecallText | None,
        Field(alias="ownerGrounds", description="Grounds the owner gave, if any."),
    ]
    phase: Annotated[RecallPhase, Field(description="OPINIONS or BALLOTS.")]
    opinions_deadline_ms: Annotated[
        TimestampMs,
        Field(alias="opinionsDeadlineMs", description="Opinions phase deadline."),
    ]
    ballots_deadline_ms: Annotated[
        TimestampMs,
        Field(alias="ballotsDeadlineMs", description="Ballots phase deadline."),
    ]
    ballots_started_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="ballotsStartedAtMs", description="Ballots phase start, null before."),
    ]
    void_cause: Annotated[
        RecallVoidCause | None,
        Field(alias="voidCause", description="NOT_RUN when voided because nobody could vote."),
    ]

    @model_validator(mode="after")
    def validate_signal_origin(self) -> Self:
        """Require the signal exactly for a SIGNAL recall.

        Args:
            None.
        Return:
            Validated recall proceedings.
        """
        from_signal = self.origin == OrganizationRecallOriginEnum.SIGNAL
        if from_signal != (self.signal is not None):
            raise ValueError("signal is set if and only if origin is SIGNAL")
        result = self
        return result


class OrganizationRecallOpinionSchema(StrictSchemaModel):
    """One elector's recorded opinion on a recall."""

    author: Annotated[
        OrganizationGovernanceNamedActorSchema,
        Field(description="Elector who gave the opinion."),
    ]
    turn_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="turnId", description="Opinion turn UUID."),
    ]
    opinion: Annotated[RecallText, Field(description="Opinion text.")]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Record time in Unix milliseconds."),
    ]


class OrganizationRecallBallotActSchema(StrictSchemaModel):
    """One elector's recorded ballot act on a recall, valid or INVALID."""

    voter: Annotated[
        OrganizationGovernanceNamedActorSchema,
        Field(description="Elector the act belongs to."),
    ]
    turn_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="turnId", description="Ballot turn UUID, null when the system recorded it."),
    ]
    kind: Annotated[RecallActKind, Field(description="YES, NO, ABSTAIN or INVALID.")]
    reason: Annotated[RecallText | None, Field(description="Reason the voter gave, if any.")]
    invalid_code: Annotated[
        RecallInvalidCode | None,
        Field(
            alias="invalidCode",
            description="MALFORMED_REPLY, NO_REPLY or ACTOR_SKIPPED for an INVALID act.",
        ),
    ]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Record time in Unix milliseconds."),
    ]


class OrganizationRecallExclusionSchema(StrictSchemaModel):
    """A member left out of the recall electorate."""

    member: Annotated[
        OrganizationGovernanceNamedActorSchema,
        Field(description="Member left out."),
    ]
    reason: Annotated[RecallExclusionReason, Field(description="UNRESPONSIVE.")]


class OrganizationRecallReviewSchema(StrictSchemaModel):
    """Cause and facts of an OPEN RECALL_REVIEW owner decision."""

    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="decisionId", description="RECALL_REVIEW owner decision UUID."),
    ]
    cause: Annotated[RecallReviewCause, Field(description="RETAINED_BEFORE or TEAM_TOO_SMALL.")]
    leader_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="leaderParticipationId", description="Leader under review."),
    ]
    leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevision", description="Leadership revision under review."),
    ]
    signal: Annotated[
        OrganizationRecallSignalSchema,
        Field(description="The escalated signal with its facts."),
    ]
    prior_motion_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="priorMotionId", description="Earlier recall that retained the leader."),
    ]
    prior_decision_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="priorDecisionId", description="Earlier owner KEEP decision."),
    ]
