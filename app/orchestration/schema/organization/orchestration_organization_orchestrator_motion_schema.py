"""Strict response contracts for the Team Leaders' vote on replacing the Orchestrator."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceNamedActorSchema,
    OrganizationGovernanceTurnSchema,
    OrganizationRecallBallotActSchema,
    OrganizationRecallExclusionSchema,
    OrganizationRecallOpinionSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationMotionTallySchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    MotionElectorateCount,
    MotionMinimumYesVotes,
    MotionRequiredQuorum,
    MotionState,
    MotionVoteCount,
    RecallFactCount,
    RecallOrigin,
    RecallPhase,
    RecallSignalState,
    RecallText,
    RecallVoidCause,
)
from app.orchestration.schema.types.organization_orchestrator_types import (
    OrchestratorLeaderStanding,
    OrchestratorMistakeFact,
    OrchestratorMotionOutcome,
    OrchestratorSignalCloseReason,
    OrchestratorSignalKind,
    OrchestratorVoidReason,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationMotionStateEnum,
    OrganizationRecallVoidCauseEnum,
)
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorLeaderStandingEnum,
    OrganizationOrchestratorMotionOutcomeEnum,
    OrganizationOrchestratorSignalKindEnum,
    OrganizationOrchestratorVoidReasonEnum,
)


class OrchestratorPoorDirectResultFactsSchema(StrictSchemaModel):
    """Facts of POOR_DIRECT_RESULT: a Mission result in a Team the Orchestrator managed directly."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team the Mission ran in."),
    ]
    team_name: Annotated[
        str | None,
        Field(alias="teamName", description="Team display name, null when it cannot be resolved."),
    ]
    leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevision", description="Team leadership revision of the result."),
    ]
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


class OrchestratorVerifierMistakeSchema(StrictSchemaModel):
    """A leader the Orchestrator approved as verifier who was later recalled or replaced."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Team successor selection that seated the leader."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team of that selection."),
    ]
    leader: Annotated[
        OrganizationGovernanceNamedActorSchema,
        Field(description="Leader the selection seated."),
    ]
    selection_opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="selectionOpenedAtMs", description="Selection open time in Unix milliseconds."),
    ]
    fact: Annotated[OrchestratorMistakeFact, Field(description="RECALLED or REPLACED.")]
    fact_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="factId", description="Record of the recall or replacement."),
    ]
    fact_at_ms: Annotated[
        TimestampMs,
        Field(alias="factAtMs", description="Time of the recall or replacement."),
    ]


class OrchestratorVerifierStandingLostFactsSchema(StrictSchemaModel):
    """Facts of VERIFIER_STANDING_LOST: the verifier mistakes counted since the baseline."""

    baseline_ms: Annotated[
        TimestampMs,
        Field(alias="baselineMs", description="Time from which mistakes are counted."),
    ]
    mistakes: Annotated[
        list[OrchestratorVerifierMistakeSchema],
        Field(description="Mistakes ordered by factAtMs, then selectionId."),
    ]


type OrchestratorSignalFactsSchema = (
    OrchestratorPoorDirectResultFactsSchema | OrchestratorVerifierStandingLostFactsSchema
)


class OrchestratorSignalSchema(StrictSchemaModel):
    """One fact-based signal that the Orchestrator should face a vote of the Team Leaders."""

    signal_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="signalId", description="Orchestrator signal UUID."),
    ]
    kind: Annotated[
        OrchestratorSignalKind,
        Field(description="POOR_DIRECT_RESULT or VERIFIER_STANDING_LOST."),
    ]
    grounds_key: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="groundsKey",
            description="The Mission, or the selection of the mistake that reached the threshold.",
        ),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Orchestrator seat revision it concerns."),
    ]
    orchestrator_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="orchestratorParticipationId", description="Orchestrator it concerns."),
    ]
    facts: Annotated[
        OrchestratorSignalFactsSchema,
        Field(description="Typed facts of the signal kind, names resolved at read time."),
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
        Field(alias="motionId", description="Vote the signal opened, if any."),
    ]
    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="decisionId", description="Owner decision it was escalated to, if any."),
    ]
    close_reason: Annotated[
        OrchestratorSignalCloseReason | None,
        Field(alias="closeReason", description="Why the signal closed, else null."),
    ]
    retry_after_ms: Annotated[
        TimestampMs | None,
        Field(alias="retryAfterMs", description="Earliest retry after a voided vote, if any."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while not closed."),
    ]

    @model_validator(mode="after")
    def validate_facts_kind(self) -> Self:
        """Require the facts object of the signal kind.

        Args:
            None.
        Return:
            Validated Orchestrator signal.
        """
        poor = self.kind == OrganizationOrchestratorSignalKindEnum.POOR_DIRECT_RESULT
        if poor != isinstance(self.facts, OrchestratorPoorDirectResultFactsSchema):
            raise ValueError("facts must be the object of the signal kind")
        result = self
        return result


class OrchestratorElectorSchema(StrictSchemaModel):
    """One Team Leader on the electorate frozen when the vote opened."""

    elector: Annotated[OrganizationGovernanceNamedActorSchema, Field(description="The leader.")]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team the elector led at open."),
    ]
    team_name: Annotated[
        str | None,
        Field(alias="teamName", description="Team display name, null when it cannot be resolved."),
    ]
    leadership_revision_at_open: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevisionAtOpen", description="Team leadership revision at open."),
    ]
    standing: Annotated[OrchestratorLeaderStanding, Field(description="COUNTED or UNRESPONSIVE.")]
    still_leader: Annotated[
        bool,
        Field(
            alias="stillLeader",
            description="Whether the elector still leads that Team at that revision (display only).",
        ),
    ]


class OrchestratorProceedingsSchema(StrictSchemaModel):
    """How an Orchestrator vote runs: origin and grounds, phase and real deadlines."""

    origin: Annotated[RecallOrigin, Field(description="SIGNAL or OWNER_REQUEST.")]
    signal: Annotated[
        OrchestratorSignalSchema | None,
        Field(description="The signal of a SIGNAL vote with its facts, else null."),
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


class OrchestratorMotionSchema(StrictSchemaModel):
    """The Team Leaders' vote on replacing the Orchestrator, with every opinion and ballot."""

    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="motionId", description="Orchestrator vote UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Seat revision of the Orchestrator voted on."),
    ]
    subject: Annotated[
        OrganizationGovernanceNamedActorSchema,
        Field(description="Orchestrator the vote is about."),
    ]
    state: Annotated[MotionState, Field(description="OPEN or CLOSED.")]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    electorate_count: Annotated[
        MotionElectorateCount,
        Field(alias="electorateCount", description="Number of COUNTED electors at open (E)."),
    ]
    required_quorum: Annotated[
        MotionRequiredQuorum,
        Field(alias="requiredQuorum", description="Quorum ceil(3E/4) frozen at open."),
    ]
    minimum_yes: Annotated[
        MotionMinimumYesVotes,
        Field(alias="minimumYes", description="YES votes needed, frozen at open."),
    ]
    outcome: Annotated[
        OrchestratorMotionOutcome | None,
        Field(description="REPLACE, RETAINED or VOIDED; null while OPEN."),
    ]
    void_reason: Annotated[
        OrchestratorVoidReason | None,
        Field(alias="voidReason", description="NOT_RUN when VOIDED."),
    ]
    tally: Annotated[
        OrganizationMotionTallySchema | None,
        Field(description="Closed tally (absent includes INVALID); null while OPEN."),
    ]
    invalid_count: Annotated[
        MotionVoteCount,
        Field(alias="invalidCount", description="INVALID ballot acts."),
    ]
    electorate: Annotated[
        list[OrchestratorElectorSchema],
        Field(
            description=(
                "Electors frozen at open, without leaders of deleted Teams; the Orchestrator is "
                "never among them."
            ),
        ),
    ]
    proceedings: Annotated[
        OrchestratorProceedingsSchema,
        Field(description="Origin, grounds, phase and deadlines of the vote."),
    ]
    opinions: Annotated[
        list[OrganizationRecallOpinionSchema],
        Field(description="Elector opinions in recording order."),
    ]
    ballot_acts: Annotated[
        list[OrganizationRecallBallotActSchema],
        Field(
            alias="ballotActs", description="Ballot acts, choice and reason, in recording order."
        ),
    ]
    exclusions: Annotated[
        list[OrganizationRecallExclusionSchema],
        Field(description="Electors left out as UNRESPONSIVE."),
    ]
    turns: Annotated[
        list[OrganizationGovernanceTurnSchema],
        Field(description="Opinion and ballot turns of the vote."),
    ]

    def _participations(self, *, standing: OrganizationOrchestratorLeaderStandingEnum) -> set[UUID]:
        """Collect the participations of the electors with one standing.

        Args:
            standing: COUNTED or UNRESPONSIVE.
        Return:
            Participation UUIDs of those electors.
        """
        result = {
            item.elector.participation_id for item in self.electorate if item.standing == standing
        }
        return result

    @model_validator(mode="after")
    def validate_participants(self) -> Self:
        """Keep the subject off the electorate and every author and voter on it.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        electorate = {item.elector.participation_id for item in self.electorate}
        excluded = {item.member.participation_id for item in self.exclusions}
        named = {item.author.participation_id for item in self.opinions} | {
            item.voter.participation_id for item in self.ballot_acts
        }
        if self.subject.participation_id in electorate | excluded:
            raise ValueError("the Orchestrator under vote is never an elector")
        if not named <= electorate:
            raise ValueError("authors and voters must all be electors")
        result = self
        return result

    @model_validator(mode="after")
    def validate_one_act_each(self) -> Self:
        """Allow at most one opinion and one ballot act per elector.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        authors = [item.author.participation_id for item in self.opinions]
        voters = [item.voter.participation_id for item in self.ballot_acts]
        if len(set(authors)) != len(authors):
            raise ValueError("an elector has at most one opinion")
        if len(set(voters)) != len(voters):
            raise ValueError("an elector has at most one ballot act")
        result = self
        return result

    @model_validator(mode="after")
    def validate_counted_electors(self) -> Self:
        """Take ballot acts only from COUNTED electors and exclude every UNRESPONSIVE one once.

        A Team delete removes its leader's elector row but not the exclusion.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        counted = self._participations(standing=OrganizationOrchestratorLeaderStandingEnum.COUNTED)
        unresponsive = self._participations(
            standing=OrganizationOrchestratorLeaderStandingEnum.UNRESPONSIVE
        )
        excluded = [item.member.participation_id for item in self.exclusions]
        if not {item.voter.participation_id for item in self.ballot_acts} <= counted:
            raise ValueError("ballot acts come only from COUNTED electors")
        absent = set(excluded) - counted - unresponsive
        if sorted(excluded) != sorted(unresponsive | absent):
            raise ValueError("exclusions name every UNRESPONSIVE elector once and no COUNTED one")
        result = self
        return result

    @model_validator(mode="after")
    def validate_counts_and_close(self) -> Self:
        """Keep E at or above the COUNTED electors and set outcome and close time when CLOSED.

        E stays as counted at open when a Team delete removes an elector row.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        counted = self._participations(standing=OrganizationOrchestratorLeaderStandingEnum.COUNTED)
        closed = self.state == OrganizationMotionStateEnum.CLOSED
        if self.electorate_count < len(counted):
            raise ValueError("electorateCount is at least the number of COUNTED electors")
        if {self.outcome is not None, self.closed_at_ms is not None} != {closed}:
            raise ValueError("outcome and closedAtMs are set if and only if CLOSED")
        result = self
        return result

    @model_validator(mode="after")
    def validate_tally(self) -> Self:
        """Set the tally exactly when CLOSED with an outcome other than VOIDED.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        counted_close = (
            self.state == OrganizationMotionStateEnum.CLOSED
            and self.outcome != OrganizationOrchestratorMotionOutcomeEnum.VOIDED
        )
        if (self.tally is not None) != counted_close:
            raise ValueError("tally is set if and only if CLOSED with an outcome other than VOIDED")
        result = self
        return result

    @model_validator(mode="after")
    def validate_void(self) -> Self:
        """Pair voidReason with a VOIDED outcome and the NOT_RUN void cause with NOT_RUN.

        Args:
            None.
        Return:
            Validated Orchestrator vote.
        """
        voided = self.outcome == OrganizationOrchestratorMotionOutcomeEnum.VOIDED
        not_run = self.void_reason == OrganizationOrchestratorVoidReasonEnum.NOT_RUN
        cause_not_run = self.proceedings.void_cause == OrganizationRecallVoidCauseEnum.NOT_RUN
        if voided != (self.void_reason is not None):
            raise ValueError("voidReason is set if and only if the outcome is VOIDED")
        if not_run != cause_not_run:
            raise ValueError(
                "proceedings.voidCause is NOT_RUN if and only if voidReason is NOT_RUN"
            )
        result = self
        return result


class OrchestratorMotionReadResponse(StrictSchemaModel):
    """One Orchestrator vote in full."""

    motion: Annotated[OrchestratorMotionSchema, Field(description="Orchestrator vote record.")]
