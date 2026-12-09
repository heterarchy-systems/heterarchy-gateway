"""Strict response contracts for selecting the next Orchestrator and the owner's decisions."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceNamedActorSchema,
    OrganizationGovernanceTurnSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationSuccessorStatementSchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionSchema,
    OrchestratorSignalSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    OwnerDecisionState,
    RecallText,
    SelectionOutcome,
    SelectionPhase,
    SelectionRound,
    SelectionState,
    SuccessorWorkCount,
)
from app.orchestration.schema.types.organization_orchestrator_types import (
    OrchestratorCandidacy,
    OrchestratorDecisionCause,
    OrchestratorDecisionKind,
    OrchestratorDisqualifiedReason,
    OrchestratorFixedRole,
    OrchestratorMemberEligibility,
    OrchestratorMemberResult,
    OrchestratorNotSelectedReason,
    OrchestratorRank,
    OrchestratorResolution,
    OrchestratorVerifierPool,
    OrchestratorVoidReason,
)
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.orchestration.utils.organization_orchestrator_rule_utils import (
    require_decision_table,
    require_retention_rule,
    require_uncounted_round,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceTurnSubjectKindEnum,
)
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorCandidacyEnum,
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorMemberEligibilityEnum,
    OrganizationOrchestratorMemberResultEnum,
)


class OrchestratorSelectionMemberSchema(StrictSchemaModel):
    """One Team Leader of the snapshot frozen when the Orchestrator selection round opened."""

    leader: Annotated[OrganizationGovernanceNamedActorSchema, Field(description="The leader.")]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team the member leads."),
    ]
    team_name: Annotated[str, Field(alias="teamName", description="Team display name.")]
    leadership_revision_at_open: Annotated[
        PositiveOrganizationRevision,
        Field(alias="leadershipRevisionAtOpen", description="Team leadership revision at open."),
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
        OrchestratorDisqualifiedReason | None,
        Field(alias="disqualifiedReason", description="Why the member did not qualify, else null."),
    ]
    eligibility: Annotated[
        OrchestratorMemberEligibility,
        Field(description="ELIGIBLE, OPEN_RECALL, OPEN_RECALL_REVIEW or UNRESPONSIVE."),
    ]
    fixed_role: Annotated[
        OrchestratorFixedRole | None,
        Field(
            alias="fixedRole",
            description="DECLINED_EARLIER or VERIFIED_EARLIER from an earlier round, else null.",
        ),
    ]
    candidacy: Annotated[
        OrchestratorCandidacy | None,
        Field(description="Statement turn result; null when no statement turn is due."),
    ]
    verifier_pool: Annotated[
        OrchestratorVerifierPool | None,
        Field(alias="verifierPool", description="Why the member may verify, else null."),
    ]
    may_verify: Annotated[
        bool | None,
        Field(alias="mayVerify", description="Whether the member may be the verifier, if known."),
    ]
    result: Annotated[
        OrchestratorMemberResult | None,
        Field(description="ACCEPTED, NOT_ACCEPTED or DROPPED, set at decide for STOOD members."),
    ]
    rank: Annotated[
        OrchestratorRank | None,
        Field(description="Rank among accepted (or referred) candidates, frozen at decide."),
    ]
    tied: Annotated[bool, Field(description="Whether the member ended in an exact tie.")]
    selected: Annotated[bool, Field(description="Whether the member was selected.")]


def _may_state(member: OrchestratorSelectionMemberSchema) -> bool:
    result = member.eligibility == OrganizationOrchestratorMemberEligibilityEnum.ELIGIBLE and (
        member.disqualified_reason,
        member.fixed_role,
    ) == (None, None)
    return result


def _may_verify(member: OrchestratorSelectionMemberSchema | None) -> bool:
    if member is None:
        return False
    result = (
        member.candidacy != OrganizationOrchestratorCandidacyEnum.STOOD
        and member.verifier_pool is not None
    )
    return result


def _accepted_rank(member: OrchestratorSelectionMemberSchema) -> int | None:
    accepted = member.result == OrganizationOrchestratorMemberResultEnum.ACCEPTED
    result = member.rank if accepted else None
    return result


class OrchestratorSelectionSchema(StrictSchemaModel):
    """One round of selecting the next Orchestrator from the Team Leaders."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Orchestrator selection UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    replacement_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="replacementId", description="Replacement the round belongs to."),
    ]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Seat revision being replaced."),
    ]
    round: Annotated[
        SelectionRound,
        Field(description="Round within this replacement (1-based)."),
    ]
    state: Annotated[SelectionState, Field(description="OPEN or CLOSED.")]
    phase: Annotated[SelectionPhase, Field(description="STATEMENTS or VERIFICATION.")]
    verifier: Annotated[
        OrganizationGovernanceNamedActorSchema | None,
        Field(description="Verifier chosen after the statements, null before."),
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
        OrchestratorNotSelectedReason | None,
        Field(alias="notSelectedReason", description="Why nobody was selected, else null."),
    ]
    void_reason: Annotated[
        OrchestratorVoidReason | None,
        Field(alias="voidReason", description="NOT_RUN or ORGANIZATION_ARCHIVED when VOIDED."),
    ]
    selected: Annotated[
        OrganizationGovernanceNamedActorSchema | None,
        Field(description="Selected leader, if SELECTED."),
    ]
    counts_as_failed_round: Annotated[
        bool | None,
        Field(
            alias="countsAsFailedRound",
            description="Whether the round counts as failed; null while OPEN.",
        ),
    ]
    members: Annotated[
        list[OrchestratorSelectionMemberSchema],
        Field(description="Leader snapshot frozen at open."),
    ]
    statements: Annotated[
        list[OrganizationSuccessorStatementSchema],
        Field(description="Recorded candidate statements with their judgments."),
    ]
    turns: Annotated[
        list[OrganizationGovernanceTurnSchema],
        Field(description="Statement and verdict turns of the round."),
    ]

    def _member(self, *, participation_id: UUID) -> OrchestratorSelectionMemberSchema | None:
        """Find the member row of one leader.

        Args:
            participation_id: Leader participation UUID.
        Return:
            The member row, or None when the leader is not a member.
        """
        matches = [
            item for item in self.members if item.leader.participation_id == participation_id
        ]
        result = matches[0] if matches else None
        return result

    @model_validator(mode="after")
    def validate_statement_turns(self) -> Self:
        """Give statement turns only to ELIGIBLE, qualified members with no fixed role.

        Args:
            None.
        Return:
            Validated Orchestrator selection.
        """
        may_state = {
            item.leader.participation_id for item in self.members if _may_state(member=item)
        }
        stating = {
            item.actor.participation_id
            for item in self.turns
            if item.subject_kind == OrganizationGovernanceTurnSubjectKindEnum.ORCHESTRATOR_STATEMENT
        } | {item.candidate.participation_id for item in self.statements}
        if not stating <= may_state:
            raise ValueError(
                "statement turns exist only for ELIGIBLE, qualified members without fixedRole"
            )
        result = self
        return result

    @model_validator(mode="after")
    def validate_verifier_and_selected(self) -> Self:
        """Keep the verifier off the STOOD members and select the best-ranked ACCEPTED member.

        Args:
            None.
        Return:
            Validated Orchestrator selection.
        """
        verifier = self.verifier
        selected = self.selected
        if verifier is not None and not _may_verify(
            member=self._member(participation_id=verifier.participation_id)
        ):
            raise ValueError("the verifier is a non-STOOD member in the verifier pool")
        if selected is not None and not self._is_best_accepted(
            participation_id=selected.participation_id
        ):
            raise ValueError("the selected member is ACCEPTED and no ACCEPTED member ranks above")
        result = self
        return result

    def _is_best_accepted(self, *, participation_id: UUID) -> bool:
        """Tell whether one member is ACCEPTED with no ACCEPTED member ranked above it.

        Args:
            participation_id: Selected leader participation UUID.
        Return:
            Whether the member may be the selected one.
        """
        member = self._member(participation_id=participation_id)
        accepted = (
            member is not None
            and member.result == OrganizationOrchestratorMemberResultEnum.ACCEPTED
        )
        rank = member.rank if member is not None else None
        ranks = [_accepted_rank(member=item) for item in self.members]
        result = accepted and (rank is None or all(item is None or item >= rank for item in ranks))
        return result

    @model_validator(mode="after")
    def validate_failed_round(self) -> Self:
        """Keep a VOIDED, owner-referred or dropped-candidates round out of the failed rounds.

        Args:
            None.
        Return:
            Validated Orchestrator selection.
        """
        require_uncounted_round(
            outcome=self.outcome,
            not_selected_reason=self.not_selected_reason,
            counts_as_failed_round=self.counts_as_failed_round,
        )
        result = self
        return result


class OrchestratorSelectionReadResponse(StrictSchemaModel):
    """One Orchestrator selection round in full."""

    selection: Annotated[
        OrchestratorSelectionSchema,
        Field(description="Orchestrator selection record."),
    ]


class OrchestratorReviewSchema(StrictSchemaModel):
    """What an ORCHESTRATOR_REVIEW decision is about, with the earlier discussion embedded."""

    signal: Annotated[
        OrchestratorSignalSchema | None,
        Field(description="The escalated signal with its facts, if a signal caused it."),
    ]
    owner_grounds: Annotated[
        RecallText | None,
        Field(alias="ownerGrounds", description="Grounds the owner gave, if any."),
    ]
    prior_motion: Annotated[
        OrchestratorMotionSchema | None,
        Field(alias="priorMotion", description="The earlier vote that retained, in full."),
    ]
    prior_decision_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="priorDecisionId", description="The earlier owner decision, if any."),
    ]


class OrchestratorAppointmentCandidateSchema(StrictSchemaModel):
    """One qualified candidate the owner may appoint, with its statement."""

    member: Annotated[
        OrchestratorSelectionMemberSchema,
        Field(description="Candidate's member row."),
    ]
    statement: Annotated[
        OrganizationSuccessorStatementSchema,
        Field(description="Candidate's statement."),
    ]


class OrchestratorAppointmentSchema(StrictSchemaModel):
    """What an ORCHESTRATOR_APPOINTMENT decision offers."""

    selection_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="selectionId", description="Selection round referred to the owner."),
    ]
    candidates: Annotated[
        list[OrchestratorAppointmentCandidateSchema],
        Field(description="Candidates in rank order."),
    ]


class OrchestratorStalledSchema(StrictSchemaModel):
    """What an ORCHESTRATOR_SELECTION_STALLED decision is about."""

    failed_rounds: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="failedRounds", description="Failed rounds in this replacement."),
    ]
    last_selection_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="lastSelectionId", description="The last round, if any."),
    ]


class OrchestratorDecisionSchema(StrictSchemaModel):
    """One Organization-level owner decision."""

    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="decisionId", description="Owner decision UUID."),
    ]
    kind: Annotated[
        OrchestratorDecisionKind,
        Field(
            description=(
                "ORCHESTRATOR_REVIEW, ORCHESTRATOR_APPOINTMENT or ORCHESTRATOR_SELECTION_STALLED."
            ),
        ),
    ]
    cause: Annotated[OrchestratorDecisionCause, Field(description="Cause allowed for the kind.")]
    state: Annotated[OwnerDecisionState, Field(description="OPEN, RESOLVED or SUPERSEDED.")]
    seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="seatRevision", description="Orchestrator seat revision it concerns."),
    ]
    opened_at_ms: Annotated[
        TimestampMs,
        Field(alias="openedAtMs", description="Open time in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    resolution: Annotated[
        OrchestratorResolution | None,
        Field(description="The owner's answer, null while unanswered."),
    ]
    appointed: Annotated[
        OrganizationGovernanceNamedActorSchema | None,
        Field(description="Leader the owner appointed, if any."),
    ]
    counts_as_retention: Annotated[
        bool | None,
        Field(
            alias="countsAsRetention",
            description="Whether a KEEP or KEEP_CURRENT counts as retention, else null.",
        ),
    ]
    allowed_resolutions: Annotated[
        list[OrchestratorResolution],
        Field(alias="allowedResolutions", description="Answers the owner may give."),
    ]
    review: Annotated[
        OrchestratorReviewSchema | None,
        Field(description="Set exactly for ORCHESTRATOR_REVIEW."),
    ]
    appointment: Annotated[
        OrchestratorAppointmentSchema | None,
        Field(description="Set exactly for ORCHESTRATOR_APPOINTMENT."),
    ]
    stalled: Annotated[
        OrchestratorStalledSchema | None,
        Field(description="Set exactly for ORCHESTRATOR_SELECTION_STALLED."),
    ]

    @model_validator(mode="after")
    def validate_kind_table(self) -> Self:
        """Keep cause and resolutions in the kind's row and set only the kind's detail object.

        Args:
            None.
        Return:
            Validated owner decision.
        """
        named = [*self.allowed_resolutions, *([self.resolution] if self.resolution else [])]
        require_decision_table(kind=self.kind, cause=self.cause, resolutions=named)
        details = (self.review is not None, self.appointment is not None, self.stalled is not None)
        expected = tuple(
            self.kind == kind
            for kind in (
                OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_REVIEW,
                OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_APPOINTMENT,
                OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_SELECTION_STALLED,
            )
        )
        if details != expected:
            raise ValueError("exactly the detail object matching the decision kind is set")
        result = self
        return result

    @model_validator(mode="after")
    def validate_retention(self) -> Self:
        """Set countsAsRetention exactly for KEEP or KEEP_CURRENT, false for too few leaders.

        Args:
            None.
        Return:
            Validated owner decision.
        """
        require_retention_rule(
            state=self.state,
            resolution=self.resolution,
            cause=self.cause,
            counts_as_retention=self.counts_as_retention,
        )
        result = self
        return result


class OrchestratorDecisionResolveResponse(StrictSchemaModel):
    """Organization-level owner decision after the resolve command (or its idempotent replay)."""

    decision: Annotated[
        OrchestratorDecisionSchema,
        Field(description="Post-command owner decision."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]
