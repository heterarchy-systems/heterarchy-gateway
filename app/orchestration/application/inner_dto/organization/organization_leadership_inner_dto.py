"""Immutable DTOs for Orchestration Leadership view and operator transitions."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_leadership_types import (
    ElectionSummaryDict,
    LeadershipReceiptDict,
    LeadershipSummaryDict,
    LeadershipViewResponseDict,
    OperatorLeadershipMutationResponseDict,
    OperatorLeadershipScopeRequestDict,
    ReviewHistoryDict,
    ReviewHistoryEntryDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeInt64,
    NonNegativeLeadershipRevision,
    PositiveLeadershipRevision,
)
from app.shared.filter_module.organization_filter import OperatorLeadershipScopeOptionalFilter
from app.shared.ingredient_element.orchestration.organization_enums import (
    ElectionStateEnum,
    LeadershipReviewPhaseEnum,
    LeadershipStateEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import validate_json_object

_OPERATOR_LEADERSHIP_REQUEST_ADAPTER = TypeAdapter(OperatorLeadershipScopeRequestDict)


def _optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ElectionSummaryDto:
    """Immutable election projection attached to a Leadership view."""

    election_id: UUID
    state: ElectionStateEnum
    ballot_deadline_ms: TimestampMs
    deadline_passed: bool
    electorate_size: NonNegativeInt64
    cast_yes: NonNegativeInt64
    cast_no: NonNegativeInt64
    cast_abstain: NonNegativeInt64

    def to_dict(self) -> ElectionSummaryDict:
        """Serialize the election summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase election summary dictionary.
        """
        result = ElectionSummaryDict(
            electionId=str(self.election_id),
            state=self.state.value,
            ballotDeadlineMs=self.ballot_deadline_ms,
            deadlinePassed=self.deadline_passed,
            electorateSize=self.electorate_size,
            castYes=self.cast_yes,
            castNo=self.cast_no,
            castAbstain=self.cast_abstain,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LeadershipSummaryDto:
    """Immutable scoped durable Leadership projection."""

    workspace_id: UUID
    activity_id: UUID | None
    team_id: UUID | None
    state: LeadershipStateEnum
    leadership_revision: NonNegativeLeadershipRevision
    leader_participation_id: UUID | None
    leader_profile_id: UUID | None
    leader_participant_id: UUID | None
    leader_display_name: str | None
    stabilization_until_ms: TimestampMs | None
    updated_at_ms: TimestampMs
    current_election: ElectionSummaryDto | None

    def to_dict(self) -> LeadershipSummaryDict:
        """Serialize the Leadership projection using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Leadership summary dictionary.
        """
        election = self.current_election.to_dict() if self.current_election is not None else None
        result = LeadershipSummaryDict(
            workspaceId=str(self.workspace_id),
            activityId=_optional_uuid(value=self.activity_id),
            teamId=_optional_uuid(value=self.team_id),
            state=self.state.value,
            leadershipRevision=self.leadership_revision,
            leaderParticipationId=_optional_uuid(value=self.leader_participation_id),
            leaderProfileId=_optional_uuid(value=self.leader_profile_id),
            leaderParticipantId=_optional_uuid(value=self.leader_participant_id),
            leaderDisplayName=self.leader_display_name,
            stabilizationUntilMs=self.stabilization_until_ms,
            updatedAtMs=self.updated_at_ms,
            currentElection=election,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewHistoryEntryDto:
    """Immutable Leadership review history entry."""

    request_id: UUID
    election_id: UUID
    created_at_ms: TimestampMs
    reason_preview: str
    phase: LeadershipReviewPhaseEnum

    def to_dict(self) -> ReviewHistoryEntryDict:
        """Serialize one review history entry using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase review history entry dictionary.
        """
        result = ReviewHistoryEntryDict(
            requestId=str(self.request_id),
            electionId=str(self.election_id),
            createdAtMs=self.created_at_ms,
            reasonPreview=self.reason_preview,
            phase=self.phase.value,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewHistoryDto:
    """Immutable bounded Leadership review history page."""

    entries: tuple[ReviewHistoryEntryDto, ...]
    next_cursor: UUID | None

    def to_dict(self) -> ReviewHistoryDict:
        """Serialize the review history page using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase review history page dictionary.
        """
        result = ReviewHistoryDict(
            entries=[entry.to_dict() for entry in self.entries],
            nextCursor=_optional_uuid(value=self.next_cursor),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LeadershipViewResponseDto:
    """Immutable Leadership view and bounded review history response."""

    leadership: LeadershipSummaryDto | None
    review_history: ReviewHistoryDto

    def to_dict(self) -> LeadershipViewResponseDict:
        """Serialize the Leadership view response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Leadership view response dictionary.
        """
        leadership = self.leadership.to_dict() if self.leadership is not None else None
        result = LeadershipViewResponseDict(
            leadership=leadership,
            reviewHistory=self.review_history.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LeadershipReceiptDto:
    """Immutable authoritative Leadership transition receipt."""

    workspace_id: UUID
    activity_id: UUID | None
    team_id: UUID | None
    state: LeadershipStateEnum
    leader_participant_id: UUID | None
    leadership_revision: NonNegativeLeadershipRevision
    stabilization_until_ms: TimestampMs | None
    updated_at_ms: TimestampMs

    def to_dict(self) -> LeadershipReceiptDict:
        """Serialize the Leadership receipt using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Leadership receipt dictionary.
        """
        result = LeadershipReceiptDict(
            workspaceId=str(self.workspace_id),
            activityId=_optional_uuid(value=self.activity_id),
            teamId=_optional_uuid(value=self.team_id),
            state=self.state.value,
            leaderParticipantId=_optional_uuid(value=self.leader_participant_id),
            leadershipRevision=self.leadership_revision,
            stabilizationUntilMs=self.stabilization_until_ms,
            updatedAtMs=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OperatorLeadershipScopeCommandDto:
    """Immutable source command for operator Leadership failover or vacate."""

    scope: WorkspaceQueryScopeDto | None
    activity_id: UUID | None
    team_id: UUID | None
    expected_leadership_revision: PositiveLeadershipRevision

    def to_dict(self) -> OperatorLeadershipScopeRequestDict:
        """Serialize the operator Leadership command omitting unset optional keys.

        Args:
            None.
        Return:
            Complete camelCase operator Leadership command dictionary.
        """
        base = OperatorLeadershipScopeRequestDict(
            expectedLeadershipRevision=self.expected_leadership_revision,
        )
        scope_payload: JsonObject | None = (
            validate_json_object(value=self.scope.to_dict()) if self.scope is not None else None
        )
        optional_fields = OperatorLeadershipScopeOptionalFilter(
            scope=scope_payload,
            activity_id=self.activity_id,
            team_id=self.team_id,
        ).to_body()
        result = _OPERATOR_LEADERSHIP_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OperatorLeadershipMutationResponseDto:
    """Immutable response for operator Leadership failover or vacate transitions."""

    record: LeadershipReceiptDto
    leadership: LeadershipSummaryDto | None

    def to_dict(self) -> OperatorLeadershipMutationResponseDict:
        """Serialize the operator Leadership mutation response using camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase operator Leadership mutation response dictionary.
        """
        leadership = self.leadership.to_dict() if self.leadership is not None else None
        result = OperatorLeadershipMutationResponseDict(
            record=self.record.to_dict(),
            leadership=leadership,
        )
        return result
