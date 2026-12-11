"""Strict response contracts for native Organization Team governance reads and commands."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationTeamLeadershipSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceTurnSchema,
    OrganizationRecallBallotActSchema,
    OrganizationRecallExclusionSchema,
    OrganizationRecallOpinionSchema,
    OrganizationRecallProceedingsSchema,
    OrganizationRecallReviewSchema,
    OrganizationRecallSignalSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    BallotChoice,
    GovernanceDecidedKind,
    GovernanceDecidedOutcome,
    GovernanceOpenedKind,
    MotionBallotSequence,
    MotionElectorateCount,
    MotionEligibility,
    MotionKind,
    MotionMinimumYesVotes,
    MotionOutcome,
    MotionPerformanceWeight,
    MotionPosition,
    MotionRegisteredMemberCount,
    MotionRequiredQuorum,
    MotionRevision,
    MotionState,
    MotionVoidReason,
    MotionVoteCount,
    OwnerDecisionKind,
    OwnerDecisionState,
    OwnerResolution,
    SelectionNotSelectedReason,
    SelectionOutcome,
    SelectionPhase,
    SelectionRound,
    SelectionState,
    SelectionVoidReason,
    SuccessorPolicyThreshold,
    SuccessorStanding,
    SuccessorWaitingReason,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceDecidedKindEnum,
    OrganizationGovernanceDecidedOutcomeEnum,
    OrganizationGovernanceLimitEnum,
    OrganizationOwnerDecisionKindEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationOwnerResolutionEnum,
    OrganizationSuccessorStandingEnum,
    OrganizationSuccessorWaitingReasonEnum,
)

_DECIDED_OUTCOMES: dict[
    OrganizationGovernanceDecidedKindEnum, tuple[OrganizationGovernanceDecidedOutcomeEnum, ...]
] = {
    OrganizationGovernanceDecidedKindEnum.RECALL: (
        OrganizationGovernanceDecidedOutcomeEnum.RECALLED,
        OrganizationGovernanceDecidedOutcomeEnum.RETAINED,
        OrganizationGovernanceDecidedOutcomeEnum.INVALIDATED,
        OrganizationGovernanceDecidedOutcomeEnum.VOIDED,
    ),
    OrganizationGovernanceDecidedKindEnum.SUCCESSOR_SELECTION: (
        OrganizationGovernanceDecidedOutcomeEnum.SELECTED,
        OrganizationGovernanceDecidedOutcomeEnum.NOT_SELECTED,
        OrganizationGovernanceDecidedOutcomeEnum.VOIDED,
    ),
}
_ALLOWED_OWNER_RESOLUTIONS: dict[
    OrganizationOwnerDecisionKindEnum, tuple[OrganizationOwnerResolutionEnum, ...]
] = {
    OrganizationOwnerDecisionKindEnum.SUCCESSOR_SELECTION_STALLED: (
        OrganizationOwnerResolutionEnum.RETRY,
        OrganizationOwnerResolutionEnum.KEEP_ORCHESTRATOR,
    ),
    OrganizationOwnerDecisionKindEnum.VERIFIER_UNAVAILABLE: (
        OrganizationOwnerResolutionEnum.REINSTATE_VERIFIER,
        OrganizationOwnerResolutionEnum.KEEP_ORCHESTRATOR,
    ),
    OrganizationOwnerDecisionKindEnum.RECALL_REVIEW: (
        OrganizationOwnerResolutionEnum.KEEP,
        OrganizationOwnerResolutionEnum.REPLACE,
    ),
}


class OrganizationMotionTallySchema(StrictSchemaModel):
    """Closed ballot tally; absent voters stay in the frozen electorate."""

    yes_count: Annotated[MotionVoteCount, Field(alias="yesCount", description="YES ballots.")]
    no_count: Annotated[MotionVoteCount, Field(alias="noCount", description="NO ballots.")]
    abstain_count: Annotated[
        MotionVoteCount,
        Field(alias="abstainCount", description="ABSTAIN ballots."),
    ]
    absent_count: Annotated[
        MotionVoteCount,
        Field(alias="absentCount", description="Electorate members without a ballot."),
    ]


class OrganizationMotionRosterEntrySchema(StrictSchemaModel):
    """One member of the roster frozen when the motion was opened."""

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
    joined: Annotated[bool, Field(description="Whether the member is currently JOINED.")]
    position: Annotated[MotionPosition, Field(description="INCUMBENT, NOMINEE or MEMBER.")]
    eligibility: Annotated[
        MotionEligibility,
        Field(description="Voter eligibility decided at open."),
    ]
    performance_disposition_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="performanceDispositionId",
            description="Disposition whose FINAL snapshot was consulted, if any.",
        ),
    ]
    accepted_weight: Annotated[
        MotionPerformanceWeight | None,
        Field(alias="acceptedWeight", description="Accepted weight of that snapshot, if any."),
    ]
    obligation_weight: Annotated[
        MotionPerformanceWeight | None,
        Field(alias="obligationWeight", description="Obligation weight of that snapshot, if any."),
    ]


class OrganizationMotionBallotSchema(StrictSchemaModel):
    """One counted ballot of a frozen electorate member (YES, NO or ABSTAIN)."""

    voter_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="voterParticipationId", description="Voter participation UUID."),
    ]
    voter_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="voterProfileId", description="Voter Agent Profile UUID."),
    ]
    sequence: Annotated[MotionBallotSequence, Field(description="Ballot sequence (1-based).")]
    choice: Annotated[BallotChoice, Field(description="YES, NO or ABSTAIN.")]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Server record time in Unix milliseconds."),
    ]


class OrganizationMotionSchema(StrictSchemaModel):
    """One recall motion, or a legacy closed successor election (OrganizationMotionWire)."""

    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="motionId", description="Motion UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Organization Team UUID."),
    ]
    kind: Annotated[
        MotionKind,
        Field(description="RECALL, or SUCCESSOR_ELECTION for a legacy read-only election."),
    ]
    state: Annotated[MotionState, Field(description="OPEN or CLOSED.")]
    revision: Annotated[MotionRevision, Field(description="Motion revision (OPEN 1, CLOSED 2).")]
    leadership_revision_at_open: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevisionAtOpen", description="Leadership revision at open."),
    ]
    leadership_revision_after: Annotated[
        PositiveOrganizationRevision | None,
        Field(
            alias="leadershipRevisionAfter",
            description="Leadership revision written by RECALLED or ELECTED, else null.",
        ),
    ]
    incumbent_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="incumbentParticipationId", description="Recalled leader (RECALL only)."),
    ]
    incumbent_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="incumbentProfileId", description="Recalled leader profile (RECALL only)."),
    ]
    nominee_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="nomineeParticipationId", description="Nominee (SUCCESSOR_ELECTION only)."),
    ]
    nominee_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="nomineeProfileId", description="Nominee profile (SUCCESSOR_ELECTION only)."),
    ]
    registered_member_count: Annotated[
        MotionRegisteredMemberCount,
        Field(alias="registeredMemberCount", description="JOINED members frozen at open (N)."),
    ]
    incumbent_included: Annotated[
        bool,
        Field(alias="incumbentIncluded", description="Whether the N=4 incumbent may vote."),
    ]
    electorate_count: Annotated[
        MotionElectorateCount,
        Field(alias="electorateCount", description="Frozen electorate size (E)."),
    ]
    required_quorum: Annotated[
        MotionRequiredQuorum,
        Field(alias="requiredQuorum", description="Quorum Q = ceil(2E/3)."),
    ]
    minimum_yes_votes: Annotated[
        MotionMinimumYesVotes,
        Field(alias="minimumYesVotes", description="Minimum YES = max(floor(E/2)+1, 2)."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    deadline_at_ms: Annotated[
        TimestampMs,
        Field(
            alias="deadlineAtMs",
            description="Decision deadline; the real ballots deadline of an agent-driven recall.",
        ),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    outcome: Annotated[MotionOutcome | None, Field(description="Outcome, null while OPEN.")]
    void_reason: Annotated[
        MotionVoidReason | None,
        Field(alias="voidReason", description="Void reason, set exactly when VOIDED."),
    ]
    lockout_until_ms: Annotated[
        TimestampMs | None,
        Field(alias="lockoutUntilMs", description="Recall lockout end set by INVALIDATED."),
    ]
    tally: Annotated[
        OrganizationMotionTallySchema | None,
        Field(description="Ballot tally, null while OPEN and when VOIDED."),
    ]
    roster: Annotated[
        list[OrganizationMotionRosterEntrySchema],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
            description="Roster frozen at open with position and eligibility.",
        ),
    ]
    ballots: Annotated[
        list[OrganizationMotionBallotSchema],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
            description="Counted ballots in sequence order.",
        ),
    ]
    proceedings: Annotated[
        OrganizationRecallProceedingsSchema | None,
        Field(description="How an agent-driven recall runs; null for a legacy operator motion."),
    ]
    opinions: Annotated[
        list[OrganizationRecallOpinionSchema],
        Field(description="Elector opinions in recording order."),
    ]
    ballot_acts: Annotated[
        list[OrganizationRecallBallotActSchema],
        Field(alias="ballotActs", description="Recorded ballot acts, valid or INVALID."),
    ]
    exclusions: Annotated[
        list[OrganizationRecallExclusionSchema],
        Field(description="Members left out of the electorate as UNRESPONSIVE."),
    ]
    turns: Annotated[
        list[OrganizationGovernanceTurnSchema],
        Field(description="Recall opinion and ballot turns in plan order."),
    ]
    invalid_count: Annotated[
        MotionVoteCount,
        Field(alias="invalidCount", description="INVALID ballot acts."),
    ]


class OrganizationMotionSummarySchema(StrictSchemaModel):
    """One motion row of the Team governance read."""

    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="motionId", description="Motion UUID."),
    ]
    kind: Annotated[MotionKind, Field(description="RECALL or SUCCESSOR_ELECTION.")]
    state: Annotated[MotionState, Field(description="OPEN or CLOSED.")]
    outcome: Annotated[MotionOutcome | None, Field(description="Outcome, null while OPEN.")]
    void_reason: Annotated[
        MotionVoidReason | None,
        Field(alias="voidReason", description="Void reason, set exactly when VOIDED."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    deadline_at_ms: Annotated[
        TimestampMs,
        Field(alias="deadlineAtMs", description="Decision deadline in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    lockout_until_ms: Annotated[
        TimestampMs | None,
        Field(alias="lockoutUntilMs", description="Recall lockout end set by INVALIDATED."),
    ]


class OrganizationSuccessorSelectionSummarySchema(StrictSchemaModel):
    """One successor selection row of the Team governance read."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Successor selection UUID."),
    ]
    round: Annotated[
        SelectionRound,
        Field(description="Selection round within one leadership revision (1-based)."),
    ]
    state: Annotated[SelectionState, Field(description="OPEN or CLOSED.")]
    phase: Annotated[SelectionPhase, Field(description="STATEMENTS or VERIFICATION.")]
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
    selected_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="selectedParticipationId", description="Selected member, if SELECTED."),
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
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]


def _validate_owner_decision_rules(*, decision: OrganizationOwnerDecisionSchema) -> None:
    """Enforce the per-kind allowedResolutions table and state/openingSelectionId pairings.

    Args:
        decision: Validated owner decision model under check.
    Return:
        None.
    """
    expected_allowed = _ALLOWED_OWNER_RESOLUTIONS[decision.kind]
    if tuple(decision.allowed_resolutions) != expected_allowed:
        raise ValueError("allowedResolutions does not match the owner decision kind table")
    is_open = decision.state == OrganizationOwnerDecisionStateEnum.OPEN
    if is_open != (decision.closed_at_ms is None):
        raise ValueError("closedAtMs must be null if and only if state is OPEN")
    is_resolved = decision.state == OrganizationOwnerDecisionStateEnum.RESOLVED
    if is_resolved != (decision.resolution is not None):
        raise ValueError("resolution must be set if and only if state is RESOLVED")
    if decision.resolution is not None and decision.resolution not in expected_allowed:
        raise ValueError("resolution is not allowed for this owner decision kind")
    is_stalled = decision.kind == OrganizationOwnerDecisionKindEnum.SUCCESSOR_SELECTION_STALLED
    if is_stalled != (decision.opening_selection_id is not None):
        raise ValueError(
            "openingSelectionId must be set if and only if kind is SUCCESSOR_SELECTION_STALLED"
        )


class OrganizationOwnerDecisionSchema(StrictSchemaModel):
    """One decision the Organization owner is asked to take for a Team."""

    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="decisionId", description="Owner decision UUID."),
    ]
    kind: Annotated[
        OwnerDecisionKind,
        Field(description="SUCCESSOR_SELECTION_STALLED, VERIFIER_UNAVAILABLE or RECALL_REVIEW."),
    ]
    state: Annotated[OwnerDecisionState, Field(description="OPEN, RESOLVED or SUPERSEDED.")]
    leadership_revision_at_open: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevisionAtOpen", description="Leadership revision at open."),
    ]
    opening_selection_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="openingSelectionId", description="Selection whose close opened it, if any."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    resolution: Annotated[
        OwnerResolution | None,
        Field(
            description=(
                "RETRY, KEEP_ORCHESTRATOR, REINSTATE_VERIFIER, KEEP or REPLACE once RESOLVED."
            ),
        ),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Resolve or supersede time, null while OPEN."),
    ]
    allowed_resolutions: Annotated[
        list[OwnerResolution],
        Field(
            alias="allowedResolutions",
            description="Answers the owner may give for this decision kind.",
        ),
    ]

    @model_validator(mode="after")
    def validate_kind_table(self) -> Self:
        """Keep allowedResolutions, resolution, and pairings within the decision kind row.

        Args:
            None.
        Return:
            Validated owner decision.
        """
        _validate_owner_decision_rules(decision=self)
        result = self
        return result


class OrganizationSuccessorWaitingSchema(StrictSchemaModel):
    """What a WAITING_REOPEN Team waits for before a new successor selection opens."""

    reason: Annotated[
        SuccessorWaitingReason,
        Field(description="REOPEN_TIMER or ORCHESTRATOR_KEPT."),
    ]
    reopen_at_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="reopenAtMs",
            description="Reopen time for REOPEN_TIMER; null for ORCHESTRATOR_KEPT.",
        ),
    ]

    @model_validator(mode="after")
    def validate_reopen_time(self) -> Self:
        """Require reopenAtMs exactly when the Team waits on the reopen timer.

        Args:
            None.
        Return:
            Validated waiting state.
        """
        timer = self.reason == OrganizationSuccessorWaitingReasonEnum.REOPEN_TIMER
        if timer != (self.reopen_at_ms is not None):
            raise ValueError("reopenAtMs is required if and only if reason is REOPEN_TIMER")
        result = self
        return result


class OrganizationSuccessorPolicySchema(StrictSchemaModel):
    """Fixed successor qualification thresholds applied by Orchestration."""

    min_accepted: Annotated[
        SuccessorPolicyThreshold,
        Field(alias="minAccepted", description="Accepted obligations a candidate needs."),
    ]
    min_high_difficulty_accepted: Annotated[
        SuccessorPolicyThreshold,
        Field(
            alias="minHighDifficultyAccepted",
            description="Accepted high-difficulty obligations a candidate needs.",
        ),
    ]
    high_difficulty_stars: Annotated[
        SuccessorPolicyThreshold,
        Field(alias="highDifficultyStars", description="Stars from which work is high difficulty."),
    ]
    min_rate_percent: Annotated[
        SuccessorPolicyThreshold,
        Field(
            alias="minRatePercent",
            description="Minimum difficulty-weighted acceptance rate in percent.",
        ),
    ]
    max_stars: Annotated[
        SuccessorPolicyThreshold,
        Field(alias="maxStars", description="Highest obligation difficulty in stars."),
    ]
    min_members_for_leader: Annotated[
        SuccessorPolicyThreshold,
        Field(
            alias="minMembersForLeader",
            description="JOINED members a Team needs to have a leader, the leader included.",
        ),
    ]


class OrganizationTeamGovernanceSchema(StrictSchemaModel):
    """Current governance state of one Team."""

    open_motion: Annotated[
        OrganizationMotionSummarySchema | None,
        Field(alias="openMotion", description="The single OPEN motion, if any."),
    ]
    recall_locked_until_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="recallLockedUntilMs",
            description="End of an active recall lockout, if any.",
        ),
    ]
    open_selection: Annotated[
        OrganizationSuccessorSelectionSummarySchema | None,
        Field(alias="openSelection", description="The OPEN successor selection, if any."),
    ]
    owner_decision: Annotated[
        OrganizationOwnerDecisionSchema | None,
        Field(alias="ownerDecision", description="The OPEN owner decision of any kind, if any."),
    ]
    owner_review: Annotated[
        OrganizationRecallReviewSchema | None,
        Field(
            alias="ownerReview",
            description="Cause and facts, set exactly when ownerDecision is a RECALL_REVIEW.",
        ),
    ]
    pending_signals: Annotated[
        list[OrganizationRecallSignalSchema],
        Field(alias="pendingSignals", description="PENDING recall signals, oldest first."),
    ]
    successor_standing: Annotated[
        SuccessorStanding,
        Field(
            alias="successorStanding",
            description=(
                "NOT_APPLICABLE, NO_QUALIFIED_MEMBER, SELECTION_DUE, SELECTION_OPEN, "
                "WAITING_REOPEN, OWNER_DECISION_DUE, OWNER_DECISION_OPEN or TEAM_TOO_SMALL."
            ),
        ),
    ]
    successor_waiting: Annotated[
        OrganizationSuccessorWaitingSchema | None,
        Field(
            alias="successorWaiting",
            description="What the Team waits for; set exactly when WAITING_REOPEN.",
        ),
    ]
    successor_policy: Annotated[
        OrganizationSuccessorPolicySchema,
        Field(alias="successorPolicy", description="Successor qualification thresholds."),
    ]

    @model_validator(mode="after")
    def validate_owner_decision_pairing(self) -> Self:
        """Pair ownerDecision with the standing and ownerReview that explain it.

        ownerDecision is any OPEN decision, so a RECALL_REVIEW can be open under any standing;
        OWNER_DECISION_OPEN still requires one.

        Args:
            None.
        Return:
            Validated Team governance state.
        """
        decision = self.owner_decision
        decision_open = (
            self.successor_standing == OrganizationSuccessorStandingEnum.OWNER_DECISION_OPEN
        )
        if decision_open and decision is None:
            raise ValueError("standing OWNER_DECISION_OPEN requires an ownerDecision")
        review_open = (
            decision is not None
            and decision.kind == OrganizationOwnerDecisionKindEnum.RECALL_REVIEW
        )
        if review_open != (self.owner_review is not None):
            raise ValueError("ownerReview is set if and only if ownerDecision is a RECALL_REVIEW")
        result = self
        return result

    @model_validator(mode="after")
    def validate_waiting_pairing(self) -> Self:
        """Pair successorWaiting with the WAITING_REOPEN standing it explains.

        Args:
            None.
        Return:
            Validated Team governance state.
        """
        waiting = self.successor_standing == OrganizationSuccessorStandingEnum.WAITING_REOPEN
        if waiting != (self.successor_waiting is not None):
            raise ValueError("successorWaiting is set if and only if standing is WAITING_REOPEN")
        result = self
        return result


class OrganizationGovernanceMutationResponse(StrictSchemaModel):
    """Governance command result (or idempotent replay) with the Team leadership state."""

    motion: Annotated[OrganizationMotionSchema, Field(description="Post-command motion.")]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Post-command Team leadership state."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationTeamGovernanceReadResponse(StrictSchemaModel):
    """Team leadership, governance state and the newest motion and selection summaries."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Organization Team UUID."),
    ]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Current Team leadership state."),
    ]
    governance: Annotated[
        OrganizationTeamGovernanceSchema,
        Field(description="Open motion, recall lockout and successor state with its policy."),
    ]
    motions: Annotated[
        list[OrganizationMotionSummarySchema],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_MOTION_SUMMARIES),
            description="Newest motions first (at most 32).",
        ),
    ]
    selections: Annotated[
        list[OrganizationSuccessorSelectionSummarySchema],
        Field(description="Newest successor selections first."),
    ]


class OrganizationMotionReadResponse(StrictSchemaModel):
    """One motion with its frozen roster, recall records and tally."""

    motion: Annotated[OrganizationMotionSchema, Field(description="Motion record.")]


class OrganizationGovernanceOpenedSchema(StrictSchemaModel):
    """The governance subject one advance opened."""

    kind: Annotated[
        GovernanceOpenedKind,
        Field(description="RECALL, SUCCESSOR_SELECTION or OWNER_DECISION."),
    ]
    id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(description="Motion, selection or owner decision UUID of that kind."),
    ]


class OrganizationGovernanceDecidedSchema(StrictSchemaModel):
    """The governance subject one advance decided, with its outcome."""

    kind: Annotated[GovernanceDecidedKind, Field(description="RECALL or SUCCESSOR_SELECTION.")]
    outcome: Annotated[
        GovernanceDecidedOutcome,
        Field(
            description=(
                "RECALLED, RETAINED, INVALIDATED (legacy operator motion) or VOIDED for RECALL; "
                "SELECTED, NOT_SELECTED or VOIDED for SUCCESSOR_SELECTION."
            ),
        ),
    ]

    @model_validator(mode="after")
    def validate_outcome_kind(self) -> Self:
        """Require an outcome that the decided kind can have.

        Args:
            None.
        Return:
            Validated decided subject.
        """
        if self.outcome not in _DECIDED_OUTCOMES[self.kind]:
            raise ValueError("outcome does not belong to the decided kind")
        result = self
        return result


class OrganizationGovernanceAdvanceSchema(StrictSchemaModel):
    """What one advance of the Team governance driver did."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Request UUID echoed from the advance request."),
    ]
    leader_released: Annotated[
        bool,
        Field(
            alias="leaderReleased",
            description="Whether the small-team rule released the leader in this call.",
        ),
    ]
    opened: Annotated[
        OrganizationGovernanceOpenedSchema | None,
        Field(description="Subject opened by this advance, if any."),
    ]
    launched_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="launchedTurnIds", description="Turns launched; they run asynchronously."),
    ]
    skipped_turn_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="skippedTurnIds", description="Turns recorded SKIPPED by this advance."),
    ]
    decided: Annotated[
        OrganizationGovernanceDecidedSchema | None,
        Field(description="Subject decided by this advance, if any."),
    ]


class OrganizationGovernanceAdvanceResponse(StrictSchemaModel):
    """Advance result with the Team governance read taken after the steps."""

    advance: Annotated[
        OrganizationGovernanceAdvanceSchema,
        Field(description="Steps this advance ran."),
    ]
    governance: Annotated[
        OrganizationTeamGovernanceReadResponse,
        Field(description="Team governance read after the steps."),
    ]
