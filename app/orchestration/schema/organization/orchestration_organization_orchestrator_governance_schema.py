"""Strict response contracts for the Organization-level governance read and commands."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceActorSchema,
    OrganizationGovernanceNamedActorSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationSuccessorPolicySchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionSchema,
    OrchestratorSignalSchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorDecisionSchema,
    OrchestratorSelectionSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    MotionMinimumYesVotes,
    MotionRequiredQuorum,
    OwnerDecisionState,
    RecallOrigin,
    SelectionOutcome,
    SelectionRound,
)
from app.orchestration.schema.types.organization_orchestrator_types import (
    OrchestratorCandidateBlock,
    OrchestratorDecidedKind,
    OrchestratorDecidedOutcome,
    OrchestratorDecisionCause,
    OrchestratorDecisionKind,
    OrchestratorDisqualifiedReason,
    OrchestratorLeaderStanding,
    OrchestratorMotionOutcome,
    OrchestratorNotSelectedReason,
    OrchestratorOpenedKind,
    OrchestratorRecallOpenedKind,
    OrchestratorReplacementCause,
    OrchestratorReplacementCloser,
    OrchestratorReplacementState,
    OrchestratorResolution,
    OrchestratorRetentionSource,
    OrchestratorSeatBasis,
    OrchestratorSeatStanding,
    OrchestratorVoidReason,
)
from app.orchestration.schema.types.organization_types import (
    NonNegativeInt64,
    NonNegativeOrganizationCount,
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.orchestration.utils.organization_orchestrator_rule_utils import (
    require_decided_outcome,
    require_decision_table,
    require_retention_rule,
    require_uncounted_round,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorMotionOutcomeEnum,
    OrganizationOrchestratorReplacementStateEnum,
    OrganizationOrchestratorSeatStandingEnum,
)

_PENDING_ONLY_DECISIONS = (
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_APPOINTMENT,
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_SELECTION_STALLED,
)


class OrchestratorRetentionSchema(StrictSchemaModel):
    """What retained the current Orchestrator."""

    source: Annotated[
        OrchestratorRetentionSource,
        Field(description="SIGNAL_VOTE, OWNER_KEEP or OWNER_KEEP_CURRENT."),
    ]
    id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(description="The vote or owner decision that retained."),
    ]
    at_ms: Annotated[TimestampMs, Field(alias="atMs", description="Retention time.")]


class OrchestratorSeatSchema(StrictSchemaModel):
    """The seated Orchestrator and its standing."""

    actor: Annotated[OrganizationGovernanceNamedActorSchema, Field(description="Orchestrator.")]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Registry revision of the seat."),
    ]
    seated_at_ms: Annotated[
        TimestampMs,
        Field(alias="seatedAtMs", description="Organization creation or end of the last seat."),
    ]
    standing: Annotated[
        OrchestratorSeatStanding,
        Field(description="SEATED or REPLACEMENT_PENDING."),
    ]
    retention: Annotated[
        OrchestratorRetentionSchema | None,
        Field(description="What retained this Orchestrator, if anything."),
    ]
    verifier_mistakes: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="verifierMistakes", description="Verifier mistakes since the baseline."),
    ]
    verifier_baseline_ms: Annotated[
        TimestampMs,
        Field(alias="verifierBaselineMs", description="Time from which mistakes are counted."),
    ]


class OrchestratorPolicySchema(StrictSchemaModel):
    """Who can vote now and the thresholds and windows of Organization-level governance."""

    leader_count: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="leaderCount", description="ACTIVE Team Leaders."),
    ]
    counted_leader_count: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="countedLeaderCount", description="ACTIVE leaders not UNRESPONSIVE (E)."),
    ]
    vote_possible: Annotated[
        bool,
        Field(alias="votePossible", description="Whether a vote is possible now (E >= 2)."),
    ]
    required_quorum: Annotated[
        MotionRequiredQuorum | None,
        Field(alias="requiredQuorum", description="Quorum now, null when no vote is possible."),
    ]
    minimum_yes: Annotated[
        MotionMinimumYesVotes | None,
        Field(
            alias="minimumYes", description="YES votes needed now, null when no vote is possible."
        ),
    ]
    opinions_window_ms: Annotated[
        NonNegativeInt64,
        Field(alias="opinionsWindowMs", description="Opinions phase length."),
    ]
    ballots_window_ms: Annotated[
        NonNegativeInt64,
        Field(alias="ballotsWindowMs", description="Ballots phase length."),
    ]
    verifier_mistakes_before_replacement: Annotated[
        NonNegativeOrganizationCount,
        Field(
            alias="verifierMistakesBeforeReplacement",
            description="Verifier mistakes that raise VERIFIER_STANDING_LOST.",
        ),
    ]
    failed_rounds_before_owner: Annotated[
        NonNegativeOrganizationCount,
        Field(
            alias="failedRoundsBeforeOwner",
            description="Failed selection rounds before the owner is asked.",
        ),
    ]
    successor_policy: Annotated[
        OrganizationSuccessorPolicySchema,
        Field(alias="successorPolicy", description="Qualification thresholds for candidates."),
    ]

    @model_validator(mode="after")
    def validate_thresholds(self) -> Self:
        """Null the thresholds exactly when no vote is possible.

        Args:
            None.
        Return:
            Validated policy.
        """
        missing = (self.required_quorum is None, self.minimum_yes is None)
        if missing != (not self.vote_possible, not self.vote_possible):
            raise ValueError(
                "requiredQuorum and minimumYes are null if and only if no vote is possible"
            )
        result = self
        return result


class OrchestratorLeaderSchema(StrictSchemaModel):
    """One ACTIVE Team Leader as an elector and a candidate."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team the leader leads."),
    ]
    team_name: Annotated[str, Field(alias="teamName", description="Team display name.")]
    leader: Annotated[OrganizationGovernanceNamedActorSchema, Field(description="The leader.")]
    leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevision", description="Current Team leadership revision."),
    ]
    standing: Annotated[OrchestratorLeaderStanding, Field(description="COUNTED or UNRESPONSIVE.")]
    candidate_block: Annotated[
        OrchestratorCandidateBlock | None,
        Field(
            alias="candidateBlock",
            description="OPEN_RECALL, OPEN_RECALL_REVIEW or UNRESPONSIVE, else null.",
        ),
    ]
    disqualified_reason: Annotated[
        OrchestratorDisqualifiedReason | None,
        Field(
            alias="disqualifiedReason", description="Why the leader does not qualify, else null."
        ),
    ]


class OrchestratorReplacementCloserSchema(StrictSchemaModel):
    """What closed a replacement."""

    kind: Annotated[
        OrchestratorReplacementCloser, Field(description="SELECTION or OWNER_DECISION.")
    ]
    id: Annotated[NonNilCanonicalOrganizationUUID, Field(description="The closing record.")]


class OrchestratorReplacementSchema(StrictSchemaModel):
    """The replacement row of the current seat."""

    replacement_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="replacementId", description="Replacement UUID."),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Seat revision being replaced."),
    ]
    state: Annotated[OrchestratorReplacementState, Field(description="PENDING, SEATED or KEPT.")]
    cause_kind: Annotated[
        OrchestratorReplacementCause,
        Field(alias="causeKind", description="MOTION or OWNER_DECISION."),
    ]
    cause_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="causeId", description="The vote or owner decision that started it."),
    ]
    failed_rounds: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="failedRounds", description="Rounds that counted as failed."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while PENDING."),
    ]
    closed_by: Annotated[
        OrchestratorReplacementCloserSchema | None,
        Field(alias="closedBy", description="What closed it, null while PENDING."),
    ]


class OrchestratorSeatHistorySchema(StrictSchemaModel):
    """One ended Orchestrator seat."""

    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Registry revision of the seat."),
    ]
    actor: Annotated[OrganizationGovernanceNamedActorSchema, Field(description="Orchestrator.")]
    seated_at_ms: Annotated[TimestampMs, Field(alias="seatedAtMs", description="Seat start.")]
    ended_at_ms: Annotated[TimestampMs, Field(alias="endedAtMs", description="Seat end.")]
    basis: Annotated[
        OrchestratorSeatBasis,
        Field(description="CREATED, SELECTED or OWNER_APPOINTED."),
    ]
    basis_ref: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="basisRef", description="Selection or owner decision that seated it, if any."),
    ]


class OrchestratorMotionSummarySchema(StrictSchemaModel):
    """One Orchestrator vote in the history."""

    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="motionId", description="Orchestrator vote UUID."),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Seat revision voted on."),
    ]
    origin: Annotated[RecallOrigin, Field(description="SIGNAL or OWNER_REQUEST.")]
    outcome: Annotated[
        OrchestratorMotionOutcome | None,
        Field(description="REPLACE, RETAINED or VOIDED; null while OPEN."),
    ]
    void_reason: Annotated[
        OrchestratorVoidReason | None,
        Field(alias="voidReason", description="Set exactly when VOIDED."),
    ]
    opened_at_ms: Annotated[TimestampMs, Field(alias="openedAtMs", description="Open time.")]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]

    @model_validator(mode="after")
    def validate_void(self) -> Self:
        """Pair voidReason with a VOIDED outcome.

        Args:
            None.
        Return:
            Validated vote summary.
        """
        voided = self.outcome == OrganizationOrchestratorMotionOutcomeEnum.VOIDED
        if voided != (self.void_reason is not None):
            raise ValueError("voidReason is set if and only if the outcome is VOIDED")
        result = self
        return result


class OrchestratorSelectionSummarySchema(StrictSchemaModel):
    """One Orchestrator selection round in the history."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Orchestrator selection UUID."),
    ]
    replacement_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="replacementId", description="Replacement the round belongs to."),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Seat revision being replaced."),
    ]
    round: Annotated[SelectionRound, Field(description="Round within the replacement.")]
    outcome: Annotated[
        SelectionOutcome | None,
        Field(description="SELECTED, NOT_SELECTED or VOIDED; null while OPEN."),
    ]
    not_selected_reason: Annotated[
        OrchestratorNotSelectedReason | None,
        Field(alias="notSelectedReason", description="Why nobody was selected, else null."),
    ]
    void_reason: Annotated[
        OrchestratorVoidReason | None,
        Field(alias="voidReason", description="Set exactly when VOIDED."),
    ]
    selected_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="selectedParticipationId", description="Selected leader, if SELECTED."),
    ]
    counts_as_failed_round: Annotated[
        bool | None,
        Field(alias="countsAsFailedRound", description="Whether the round counts as failed."),
    ]
    opened_at_ms: Annotated[TimestampMs, Field(alias="openedAtMs", description="Open time.")]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]

    @model_validator(mode="after")
    def validate_failed_round(self) -> Self:
        """Keep a VOIDED, owner-referred or dropped-candidates round out of the failed rounds.

        Args:
            None.
        Return:
            Validated selection summary.
        """
        require_uncounted_round(
            outcome=self.outcome,
            not_selected_reason=self.not_selected_reason,
            counts_as_failed_round=self.counts_as_failed_round,
        )
        result = self
        return result


class OrchestratorDecisionSummarySchema(StrictSchemaModel):
    """One Organization-level owner decision in the history."""

    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="decisionId", description="Owner decision UUID."),
    ]
    kind: Annotated[OrchestratorDecisionKind, Field(description="Decision kind.")]
    cause: Annotated[OrchestratorDecisionCause, Field(description="Cause allowed for the kind.")]
    state: Annotated[OwnerDecisionState, Field(description="OPEN, RESOLVED or SUPERSEDED.")]
    resolution: Annotated[
        OrchestratorResolution | None,
        Field(description="The owner's answer, null while unanswered."),
    ]
    counts_as_retention: Annotated[
        bool | None,
        Field(alias="countsAsRetention", description="Set for a KEEP or KEEP_CURRENT answer."),
    ]
    opened_at_ms: Annotated[TimestampMs, Field(alias="openedAtMs", description="Open time.")]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]

    @model_validator(mode="after")
    def validate_table_and_retention(self) -> Self:
        """Keep cause and resolution in the kind's row and apply the retention rule.

        Args:
            None.
        Return:
            Validated decision summary.
        """
        require_decision_table(
            kind=self.kind,
            cause=self.cause,
            resolutions=[self.resolution] if self.resolution else [],
        )
        require_retention_rule(
            state=self.state,
            resolution=self.resolution,
            cause=self.cause,
            counts_as_retention=self.counts_as_retention,
        )
        result = self
        return result


class OrchestratorHistorySchema(StrictSchemaModel):
    """Ended seats, votes, selection rounds and owner decisions, each newest first."""

    seats: Annotated[list[OrchestratorSeatHistorySchema], Field(description="Ended seats.")]
    motions: Annotated[list[OrchestratorMotionSummarySchema], Field(description="Votes.")]
    selections: Annotated[
        list[OrchestratorSelectionSummarySchema],
        Field(description="Selection rounds."),
    ]
    decisions: Annotated[
        list[OrchestratorDecisionSummarySchema],
        Field(description="Owner decisions."),
    ]


class OrchestratorGovernanceReadResponse(StrictSchemaModel):
    """Organization-level governance: the Orchestrator seat, the leaders and what is open."""

    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    orchestrator: Annotated[OrchestratorSeatSchema, Field(description="The seated Orchestrator.")]
    policy: Annotated[OrchestratorPolicySchema, Field(description="Vote and selection policy.")]
    leaders: Annotated[
        list[OrchestratorLeaderSchema],
        Field(description="ACTIVE Team Leaders in Team order."),
    ]
    pending_signals: Annotated[
        list[OrchestratorSignalSchema],
        Field(alias="pendingSignals", description="PENDING signals, oldest first."),
    ]
    replacement: Annotated[
        OrchestratorReplacementSchema | None,
        Field(description="Replacement row of the current seat, if any."),
    ]
    motion: Annotated[
        OrchestratorMotionSchema | None,
        Field(description="The OPEN vote, if any."),
    ]
    selection: Annotated[
        OrchestratorSelectionSchema | None,
        Field(description="The OPEN selection round, if any."),
    ]
    owner_decision: Annotated[
        OrchestratorDecisionSchema | None,
        Field(alias="ownerDecision", description="The OPEN owner decision, if any."),
    ]
    history: Annotated[OrchestratorHistorySchema, Field(description="Newest-first history.")]

    @model_validator(mode="after")
    def validate_one_subject(self) -> Self:
        """Allow at most one OPEN Organization-level subject.

        Args:
            None.
        Return:
            Validated governance read.
        """
        subjects = (self.motion, self.selection, self.owner_decision)
        if sum(item is not None for item in subjects) > 1:
            raise ValueError("at most one of motion, selection and ownerDecision is set")
        result = self
        return result

    @model_validator(mode="after")
    def validate_replacement_pending(self) -> Self:
        """Pair REPLACEMENT_PENDING with a PENDING replacement row.

        Args:
            None.
        Return:
            Validated governance read.
        """
        standing_pending = (
            self.orchestrator.standing
            == OrganizationOrchestratorSeatStandingEnum.REPLACEMENT_PENDING
        )
        row_state = self.replacement.state if self.replacement is not None else None
        if standing_pending != (row_state == OrganizationOrchestratorReplacementStateEnum.PENDING):
            raise ValueError(
                "standing is REPLACEMENT_PENDING if and only if the replacement is PENDING"
            )
        result = self
        return result

    @model_validator(mode="after")
    def validate_pending_subjects(self) -> Self:
        """Open no vote or review while pending; open a selection, appointment or stall only then.

        Args:
            None.
        Return:
            Validated governance read.
        """
        pending = (
            self.orchestrator.standing
            == OrganizationOrchestratorSeatStandingEnum.REPLACEMENT_PENDING
        )
        kind = self.owner_decision.kind if self.owner_decision is not None else None
        review_or_vote = (
            self.motion is not None
            or kind == OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_REVIEW
        )
        needs_pending = self.selection is not None or kind in _PENDING_ONLY_DECISIONS
        if pending and review_or_vote:
            raise ValueError("no vote or ORCHESTRATOR_REVIEW is open while REPLACEMENT_PENDING")
        if needs_pending and not pending:
            raise ValueError(
                "a selection, appointment or stalled decision implies REPLACEMENT_PENDING"
            )
        result = self
        return result


class OrchestratorOpenedSchema(StrictSchemaModel):
    """The Organization-level subject one advance opened."""

    kind: Annotated[
        OrchestratorOpenedKind,
        Field(description="MOTION, SELECTION or OWNER_DECISION."),
    ]
    id: Annotated[NonNilCanonicalOrganizationUUID, Field(description="The opened record.")]


class OrchestratorRecallOpenedSchema(StrictSchemaModel):
    """What an owner request to replace the Orchestrator opened."""

    kind: Annotated[OrchestratorRecallOpenedKind, Field(description="MOTION or OWNER_DECISION.")]
    id: Annotated[NonNilCanonicalOrganizationUUID, Field(description="The opened record.")]


class OrchestratorDecidedSchema(StrictSchemaModel):
    """The Organization-level subject one advance decided, with its outcome."""

    kind: Annotated[OrchestratorDecidedKind, Field(description="MOTION or SELECTION.")]
    id: Annotated[NonNilCanonicalOrganizationUUID, Field(description="The decided record.")]
    outcome: Annotated[
        OrchestratorDecidedOutcome,
        Field(
            description=(
                "REPLACE, RETAINED or VOIDED for MOTION; SELECTED, NOT_SELECTED or VOIDED for "
                "SELECTION."
            ),
        ),
    ]

    @model_validator(mode="after")
    def validate_outcome_kind(self) -> Self:
        """Keep the outcome within its kind's list.

        Args:
            None.
        Return:
            Validated decided subject.
        """
        require_decided_outcome(kind=self.kind, outcome=self.outcome)
        result = self
        return result


class OrchestratorSeatedSchema(StrictSchemaModel):
    """The Orchestrator one advance seated."""

    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Registry revision of the new seat."),
    ]
    actor: Annotated[OrganizationGovernanceActorSchema, Field(description="New Orchestrator.")]


class OrchestratorAdvanceSchema(StrictSchemaModel):
    """What one Organization-level advance did."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Echoed request UUID."),
    ]
    opened: Annotated[
        OrchestratorOpenedSchema | None,
        Field(description="Subject this advance opened, if any."),
    ]
    launched_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="launchedTurnIds", description="Turns this advance dispatched."),
    ]
    skipped_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="skippedTurnIds", description="Turns this advance skipped."),
    ]
    decided: Annotated[
        OrchestratorDecidedSchema | None,
        Field(description="Subject this advance decided, if any."),
    ]
    seated: Annotated[
        OrchestratorSeatedSchema | None,
        Field(description="Orchestrator this advance seated, if any."),
    ]


class OrchestratorAdvanceResponse(StrictSchemaModel):
    """Organization-level advance result with the governance read after it."""

    advance: Annotated[OrchestratorAdvanceSchema, Field(description="What the advance did.")]
    governance: Annotated[
        OrchestratorGovernanceReadResponse,
        Field(description="Organization-level governance after the advance."),
    ]


class OrchestratorRecallOpenResponse(StrictSchemaModel):
    """Owner request to replace the Orchestrator (or its replay) with the governance after it."""

    opened: Annotated[OrchestratorRecallOpenedSchema, Field(description="What the request opened.")]
    governance: Annotated[
        OrchestratorGovernanceReadResponse,
        Field(description="Organization-level governance after the request."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]
