"""Closed wire dictionaries owned by Leadership view and operator mutation DTOs."""

from typing import NotRequired

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeInt64,
    NonNegativeLeadershipRevision,
    PositiveLeadershipRevision,
)


class ElectionSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase election projection dictionary."""

    electionId: str
    state: str
    ballotDeadlineMs: TimestampMs
    deadlinePassed: bool
    electorateSize: NonNegativeInt64
    castYes: NonNegativeInt64
    castNo: NonNegativeInt64
    castAbstain: NonNegativeInt64


class LeadershipSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Leadership projection dictionary."""

    workspaceId: str
    activityId: str | None
    teamId: str | None
    state: str
    leadershipRevision: NonNegativeLeadershipRevision
    leaderParticipationId: str | None
    leaderProfileId: str | None
    leaderParticipantId: str | None
    leaderDisplayName: str | None
    stabilizationUntilMs: TimestampMs | None
    updatedAtMs: TimestampMs
    currentElection: ElectionSummaryDict | None


class ReviewHistoryEntryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Leadership review history entry dictionary."""

    requestId: str
    electionId: str
    createdAtMs: TimestampMs
    reasonPreview: str
    phase: str


class ReviewHistoryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Leadership review history page dictionary."""

    entries: list[ReviewHistoryEntryDict]
    nextCursor: str | None


class LeadershipViewResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Leadership view response dictionary."""

    leadership: LeadershipSummaryDict | None
    reviewHistory: ReviewHistoryDict


class LeadershipReceiptDict(TypedDict, total=True, closed=True):
    """Complete camelCase durable Leadership receipt dictionary."""

    workspaceId: str
    activityId: str | None
    teamId: str | None
    state: str
    leaderParticipantId: str | None
    leadershipRevision: NonNegativeLeadershipRevision
    stabilizationUntilMs: TimestampMs | None
    updatedAtMs: TimestampMs


class OperatorLeadershipScopeRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase operator Leadership failover or vacate request dictionary."""

    expectedLeadershipRevision: PositiveLeadershipRevision
    scope: NotRequired[WorkspaceQueryScopeDict]
    activityId: NotRequired[str]
    teamId: NotRequired[str]


class OperatorLeadershipMutationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase operator Leadership mutation response dictionary."""

    record: LeadershipReceiptDict
    leadership: LeadershipSummaryDict | None
