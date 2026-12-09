"""Immutable DTOs for the system-run successor selection reads and operator commands."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationOwnerDecisionDto,
    OrganizationTeamGovernanceReadResponseDto,
    optional_label,
    optional_uuid,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_succession_types import (
    OrganizationGovernanceActorDict,
    OrganizationGovernanceTurnDict,
    OrganizationOwnerDecisionResolveResponseDict,
    OrganizationSuccessorAdvanceDict,
    OrganizationSuccessorAdvanceResponseDict,
    OrganizationSuccessorJudgmentDict,
    OrganizationSuccessorSelectionDict,
    OrganizationSuccessorSelectionMemberDict,
    OrganizationSuccessorSelectionReadResponseDict,
    OrganizationSuccessorStatementDict,
    OrganizationSuccessorStatementSectionsDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_governance_types import (
    GovernanceTurnAttempt,
    GovernanceTurnReleaseCount,
    SelectionRound,
    SuccessorWorkCount,
)
from app.orchestration.schema.types.organization_types import PositiveOrganizationRevision
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationGovernanceTurnStateEnum,
    OrganizationGovernanceTurnSubjectKindEnum,
    OrganizationSuccessorCriterionEnum,
    OrganizationSuccessorDisqualifiedReasonEnum,
    OrganizationSuccessorJudgmentEnum,
    OrganizationSuccessorMemberStandingEnum,
    OrganizationSuccessorNotSelectedReasonEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
    OrganizationSuccessorSelectionPhaseEnum,
    OrganizationSuccessorSelectionStateEnum,
    OrganizationSuccessorSelectionVoidReasonEnum,
    OrganizationSuccessorStatementInvalidReasonEnum,
    OrganizationSuccessorStatementStateEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceActorDto:
    """Immutable participant of a governance record."""

    participation_id: UUID
    profile_id: UUID

    def to_dict(self) -> OrganizationGovernanceActorDict:
        """Serialize the actor using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase governance actor dictionary.
        """
        result = OrganizationGovernanceActorDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorSelectionMemberDto:
    """Immutable member of the qualification snapshot frozen at open."""

    participation_id: UUID
    profile_id: UUID
    joined_at_ms: TimestampMs
    accepted_count: SuccessorWorkCount
    high_difficulty_accepted_count: SuccessorWorkCount
    accepted_weight: SuccessorWorkCount
    assigned_weight: SuccessorWorkCount
    disqualified_reason: OrganizationSuccessorDisqualifiedReasonEnum | None
    standing: OrganizationSuccessorMemberStandingEnum | None
    tied: bool
    selected: bool

    def to_dict(self) -> OrganizationSuccessorSelectionMemberDict:
        """Serialize the member snapshot using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase selection member dictionary.
        """
        result = OrganizationSuccessorSelectionMemberDict(
            participationId=str(self.participation_id),
            profileId=str(self.profile_id),
            joinedAtMs=self.joined_at_ms,
            acceptedCount=self.accepted_count,
            highDifficultyAcceptedCount=self.high_difficulty_accepted_count,
            acceptedWeight=self.accepted_weight,
            assignedWeight=self.assigned_weight,
            disqualifiedReason=optional_label(value=self.disqualified_reason),
            standing=optional_label(value=self.standing),
            tied=self.tied,
            selected=self.selected,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorStatementSectionsDto:
    """Immutable sections and citations of a VALID statement."""

    goal: str
    plan: str
    risks: str
    handover: str
    citations: tuple[UUID, ...]

    def to_dict(self) -> OrganizationSuccessorStatementSectionsDict:
        """Serialize the sections using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase statement sections dictionary.
        """
        result = OrganizationSuccessorStatementSectionsDict(
            goal=self.goal,
            plan=self.plan,
            risks=self.risks,
            handover=self.handover,
            citations=[str(item) for item in self.citations],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorJudgmentDto:
    """Immutable verifier judgment of one criterion."""

    criterion: OrganizationSuccessorCriterionEnum
    judgment: OrganizationSuccessorJudgmentEnum
    evidence: str | None

    def to_dict(self) -> OrganizationSuccessorJudgmentDict:
        """Serialize the judgment using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase criterion judgment dictionary.
        """
        result = OrganizationSuccessorJudgmentDict(
            criterion=self.criterion.value,
            judgment=self.judgment.value,
            evidence=self.evidence,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorStatementDto:
    """Immutable candidate statement with its judgments."""

    turn_id: UUID
    candidate: OrganizationGovernanceActorDto
    state: OrganizationSuccessorStatementStateEnum
    invalid_reason: OrganizationSuccessorStatementInvalidReasonEnum | None
    decline_reason: str | None
    sections: OrganizationSuccessorStatementSectionsDto | None
    recorded_at_ms: TimestampMs
    judgments: tuple[OrganizationSuccessorJudgmentDto, ...]

    def to_dict(self) -> OrganizationSuccessorStatementDict:
        """Serialize the statement using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase candidate statement dictionary.
        """
        result = OrganizationSuccessorStatementDict(
            turnId=str(self.turn_id),
            candidate=self.candidate.to_dict(),
            state=self.state.value,
            invalidReason=optional_label(value=self.invalid_reason),
            declineReason=self.decline_reason,
            sections=self.sections.to_dict() if self.sections is not None else None,
            recordedAtMs=self.recorded_at_ms,
            judgments=[item.to_dict() for item in self.judgments],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationGovernanceTurnDto:
    """Immutable backend-driven governance turn."""

    turn_id: UUID
    subject_kind: OrganizationGovernanceTurnSubjectKindEnum
    subject_id: UUID
    actor: OrganizationGovernanceActorDto
    attempt: GovernanceTurnAttempt
    state: OrganizationGovernanceTurnStateEnum
    engine: str | None
    model: str | None
    run_id: UUID | None
    failure_code: str | None
    release_count: GovernanceTurnReleaseCount
    last_release_code: str | None
    created_at_ms: TimestampMs
    finished_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationGovernanceTurnDict:
        """Serialize the turn using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase governance turn dictionary.
        """
        result = OrganizationGovernanceTurnDict(
            turnId=str(self.turn_id),
            subjectKind=self.subject_kind.value,
            subjectId=str(self.subject_id),
            actor=self.actor.to_dict(),
            attempt=self.attempt,
            state=self.state.value,
            engine=self.engine,
            model=self.model,
            runId=optional_uuid(value=self.run_id),
            failureCode=self.failure_code,
            releaseCount=self.release_count,
            lastReleaseCode=self.last_release_code,
            createdAtMs=self.created_at_ms,
            finishedAtMs=self.finished_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorSelectionDto:
    """Immutable successor selection in full."""

    selection_id: UUID
    organization_id: UUID
    team_id: UUID
    round: SelectionRound
    state: OrganizationSuccessorSelectionStateEnum
    phase: OrganizationSuccessorSelectionPhaseEnum
    leadership_revision_at_open: PositiveOrganizationRevision
    leadership_revision_after: PositiveOrganizationRevision | None
    excluded: OrganizationGovernanceActorDto | None
    verifier: OrganizationGovernanceActorDto
    opened_at_ms: TimestampMs
    statements_deadline_ms: TimestampMs
    verification_deadline_ms: TimestampMs
    verification_started_at_ms: TimestampMs | None
    closed_at_ms: TimestampMs | None
    outcome: OrganizationSuccessorSelectionOutcomeEnum | None
    not_selected_reason: OrganizationSuccessorNotSelectedReasonEnum | None
    void_reason: OrganizationSuccessorSelectionVoidReasonEnum | None
    selected: OrganizationGovernanceActorDto | None
    members: tuple[OrganizationSuccessorSelectionMemberDto, ...]
    statements: tuple[OrganizationSuccessorStatementDto, ...]
    turns: tuple[OrganizationGovernanceTurnDto, ...]

    def to_dict(self) -> OrganizationSuccessorSelectionDict:
        """Serialize the selection using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor selection dictionary.
        """
        result = OrganizationSuccessorSelectionDict(
            selectionId=str(self.selection_id),
            organizationId=str(self.organization_id),
            teamId=str(self.team_id),
            round=self.round,
            state=self.state.value,
            phase=self.phase.value,
            leadershipRevisionAtOpen=self.leadership_revision_at_open,
            leadershipRevisionAfter=self.leadership_revision_after,
            excluded=self.excluded.to_dict() if self.excluded is not None else None,
            verifier=self.verifier.to_dict(),
            openedAtMs=self.opened_at_ms,
            statementsDeadlineMs=self.statements_deadline_ms,
            verificationDeadlineMs=self.verification_deadline_ms,
            verificationStartedAtMs=self.verification_started_at_ms,
            closedAtMs=self.closed_at_ms,
            outcome=optional_label(value=self.outcome),
            notSelectedReason=optional_label(value=self.not_selected_reason),
            voidReason=optional_label(value=self.void_reason),
            selected=self.selected.to_dict() if self.selected is not None else None,
            members=[item.to_dict() for item in self.members],
            statements=[item.to_dict() for item in self.statements],
            turns=[item.to_dict() for item in self.turns],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorSelectionReadResponseDto:
    """Immutable single successor selection read."""

    selection: OrganizationSuccessorSelectionDto

    def to_dict(self) -> OrganizationSuccessorSelectionReadResponseDict:
        """Serialize the selection read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase successor selection read response dictionary.
        """
        result = OrganizationSuccessorSelectionReadResponseDict(selection=self.selection.to_dict())
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorAdvanceDto:
    """Immutable record of the steps one advance ran."""

    request_id: UUID
    opened_selection_id: UUID | None
    launched_turn_ids: tuple[UUID, ...]
    skipped_turn_ids: tuple[UUID, ...]
    decided_outcome: OrganizationSuccessorSelectionOutcomeEnum | None

    def to_dict(self) -> OrganizationSuccessorAdvanceDict:
        """Serialize the advance result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase advance result dictionary.
        """
        result = OrganizationSuccessorAdvanceDict(
            requestId=str(self.request_id),
            openedSelectionId=optional_uuid(value=self.opened_selection_id),
            launchedTurnIds=[str(item) for item in self.launched_turn_ids],
            skippedTurnIds=[str(item) for item in self.skipped_turn_ids],
            decidedOutcome=optional_label(value=self.decided_outcome),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSuccessorAdvanceResponseDto:
    """Immutable advance result with the Team governance read after the steps."""

    advance: OrganizationSuccessorAdvanceDto
    governance: OrganizationTeamGovernanceReadResponseDto

    def to_dict(self) -> OrganizationSuccessorAdvanceResponseDict:
        """Serialize the advance response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase advance response dictionary.
        """
        result = OrganizationSuccessorAdvanceResponseDict(
            advance=self.advance.to_dict(),
            governance=self.governance.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationOwnerDecisionResolveResponseDto:
    """Immutable owner decision resolve result or idempotent replay."""

    decision: OrganizationOwnerDecisionDto
    replayed: bool

    def to_dict(self) -> OrganizationOwnerDecisionResolveResponseDict:
        """Serialize the resolve result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase owner decision resolve response dictionary.
        """
        result = OrganizationOwnerDecisionResolveResponseDict(
            decision=self.decision.to_dict(),
            replayed=self.replayed,
        )
        return result
