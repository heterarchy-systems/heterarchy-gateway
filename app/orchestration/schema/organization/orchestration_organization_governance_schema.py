"""Strict response contracts for native Organization Team governance routes (slice-3 v1.1)."""

from typing import Annotated

from pydantic import Field

from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationTeamLeadershipSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    BallotChoice,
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
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceLimitEnum,
)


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
    """One immutable ballot of a frozen electorate member."""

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
    """One recall or successor election motion (OrganizationMotionWire)."""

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
    kind: Annotated[MotionKind, Field(description="RECALL or SUCCESSOR_ELECTION.")]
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
        Field(alias="deadlineAtMs", description="Decision deadline in Unix milliseconds."),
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
            description="Ballots in sequence order.",
        ),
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


class OrganizationGovernanceMutationResponse(StrictSchemaModel):
    """Governance command result (or idempotent replay) with the Team leadership state."""

    motion: Annotated[OrganizationMotionSchema, Field(description="Post-command motion.")]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Post-command Team leadership state."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationTeamGovernanceReadResponse(StrictSchemaModel):
    """Team leadership, governance state and the newest motion summaries."""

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
        Field(description="Open motion and recall lockout."),
    ]
    motions: Annotated[
        list[OrganizationMotionSummarySchema],
        Field(
            max_length=int(OrganizationGovernanceLimitEnum.MAX_MOTION_SUMMARIES),
            description="Newest motions first (at most 32).",
        ),
    ]


class OrganizationMotionReadResponse(StrictSchemaModel):
    """One motion with its frozen roster, ballots and tally."""

    motion: Annotated[OrganizationMotionSchema, Field(description="Motion record.")]
