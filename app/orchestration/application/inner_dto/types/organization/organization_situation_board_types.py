"""Closed camelCase wire dictionaries for the Situation Board (B7 and G7)."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import NonNegativeOrganizationCount


class SituationBoardBucketCountsDict(TypedDict, total=True, closed=True):
    """Complete camelCase bucket count histogram dictionary."""

    needsOwner: NonNegativeOrganizationCount
    readyForReview: NonNegativeOrganizationCount
    inProgress: NonNegativeOrganizationCount
    blocked: NonNegativeOrganizationCount
    completed: NonNegativeOrganizationCount


class SituationBoardDrillDownDict(TypedDict, total=True, closed=True):
    """Complete camelCase drill-down target dictionary."""

    target: str
    dagRunId: str | None
    organizationId: str | None
    teamId: str | None
    decisionId: str | None
    missionId: str | None
    discussionSessionId: str | None
    scheduleId: str | None


class BackendSituationBoardItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend B7 Situation Board item dictionary."""

    itemId: str
    kind: str
    bucket: str
    waitReason: str
    title: str
    stateLabel: str
    statusDetail: str | None
    teamId: str | None
    teamName: str | None
    organizationId: str | None
    subjectId: str
    artifactHint: str | None
    startedAtMs: TimestampMs
    waitingOwnerSinceMs: TimestampMs | None
    lastActivityAtMs: TimestampMs
    nextDeadlineAtMs: TimestampMs | None
    drillDown: SituationBoardDrillDownDict


class GatewaySituationBoardItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway G7 Situation Board item dictionary."""

    itemId: str
    kind: str
    bucket: str
    waitReason: str
    title: str
    stateLabel: str
    statusDetail: str | None
    teamId: str | None
    teamName: str | None
    organizationId: str | None
    subjectId: str
    artifactHint: str | None
    startedAtMs: TimestampMs
    waitingOwnerSinceMs: TimestampMs | None
    lastActivityAtMs: TimestampMs
    nextDeadlineAtMs: TimestampMs | None
    drillDown: SituationBoardDrillDownDict


class BackendSituationBoardUpcomingItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend B7 upcoming deadline dictionary."""

    eventId: str
    kind: str
    title: str
    dueAtMs: TimestampMs
    teamId: str | None
    teamName: str | None
    itemId: str | None


class GatewaySituationBoardUpcomingItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway G7 upcoming event dictionary."""

    eventId: str
    kind: str
    title: str
    dueAtMs: TimestampMs
    teamId: str | None
    teamName: str | None
    itemId: str | None


class WorkspaceSituationBoardResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend B7 workspace Situation Board response dictionary."""

    workspaceId: str
    organizationId: str | None
    organizationName: str | None
    generatedAtMs: TimestampMs
    counts: SituationBoardBucketCountsDict
    items: list[BackendSituationBoardItemDict]
    upcoming: list[BackendSituationBoardUpcomingItemDict]


class ProjectSituationBoardResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway G7 project Situation Board response dictionary."""

    projectId: str
    projectName: str
    workspaceId: str
    organizationId: str | None
    organizationName: str | None
    generatedAtMs: TimestampMs
    counts: SituationBoardBucketCountsDict
    items: list[GatewaySituationBoardItemDict]
    upcoming: list[GatewaySituationBoardUpcomingItemDict]
