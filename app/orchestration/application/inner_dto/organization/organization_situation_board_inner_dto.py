"""Immutable DTOs for the Situation Board (B7 and G7)."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    optional_uuid,
)
from app.orchestration.application.inner_dto.types.organization.organization_situation_board_types import (
    BackendSituationBoardItemDict,
    BackendSituationBoardUpcomingItemDict,
    GatewaySituationBoardItemDict,
    GatewaySituationBoardUpcomingItemDict,
    SituationBoardBucketCountsDict,
    SituationBoardDrillDownDict,
    WorkspaceSituationBoardResponseDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import NonNegativeOrganizationCount
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    BackendSituationBoardItemKindEnum,
    BackendSituationBoardUpcomingKindEnum,
    GatewaySituationBoardItemKindEnum,
    GatewaySituationBoardUpcomingKindEnum,
    SituationBoardBucketEnum,
    SituationBoardDrillDownTargetEnum,
    SituationBoardWaitReasonEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class SituationBoardBucketCountsDto:
    """Immutable bucket count histogram across Situation Board items."""

    needs_owner: NonNegativeOrganizationCount
    ready_for_review: NonNegativeOrganizationCount
    in_progress: NonNegativeOrganizationCount
    blocked: NonNegativeOrganizationCount
    completed: NonNegativeOrganizationCount

    def to_dict(self) -> SituationBoardBucketCountsDict:
        """Serialize the bucket count histogram using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase bucket counts dictionary.
        """
        result = SituationBoardBucketCountsDict(
            needsOwner=self.needs_owner,
            readyForReview=self.ready_for_review,
            inProgress=self.in_progress,
            blocked=self.blocked,
            completed=self.completed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunDrillDownDto:
    """Drill-down navigation target pointing to one autonomous DAG run."""

    dag_run_id: UUID
    organization_id: UUID | None
    team_id: UUID | None

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the DAG-run drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.DAG_RUN.value,
            dagRunId=str(self.dag_run_id),
            organizationId=optional_uuid(value=self.organization_id),
            teamId=optional_uuid(value=self.team_id),
            decisionId=None,
            missionId=None,
            discussionSessionId=None,
            scheduleId=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class GovernanceDrillDownDto:
    """Drill-down navigation target pointing to an Organization governance view."""

    organization_id: UUID
    team_id: UUID | None
    decision_id: UUID | None

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the governance drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.GOVERNANCE.value,
            dagRunId=None,
            organizationId=str(self.organization_id),
            teamId=optional_uuid(value=self.team_id),
            decisionId=optional_uuid(value=self.decision_id),
            missionId=None,
            discussionSessionId=None,
            scheduleId=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionInboxDrillDownDto:
    """Drill-down navigation target pointing to one open owner decision."""

    organization_id: UUID
    decision_id: UUID
    team_id: UUID | None

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the decision-inbox drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.DECISION_INBOX.value,
            dagRunId=None,
            organizationId=str(self.organization_id),
            teamId=optional_uuid(value=self.team_id),
            decisionId=str(self.decision_id),
            missionId=None,
            discussionSessionId=None,
            scheduleId=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class MissionDrillDownDto:
    """Drill-down navigation target pointing to one Organization Team mission."""

    organization_id: UUID
    team_id: UUID
    mission_id: UUID

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the mission drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.MISSION.value,
            dagRunId=None,
            organizationId=str(self.organization_id),
            teamId=str(self.team_id),
            decisionId=None,
            missionId=str(self.mission_id),
            discussionSessionId=None,
            scheduleId=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscussionDrillDownDto:
    """Drill-down navigation target pointing to one Discussion Arena session."""

    discussion_session_id: str
    organization_id: UUID | None
    team_id: UUID | None

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the discussion drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.DISCUSSION.value,
            dagRunId=None,
            organizationId=optional_uuid(value=self.organization_id),
            teamId=optional_uuid(value=self.team_id),
            decisionId=None,
            missionId=None,
            discussionSessionId=self.discussion_session_id,
            scheduleId=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleDrillDownDto:
    """Drill-down navigation target pointing to one Console schedule."""

    schedule_id: str
    organization_id: UUID | None
    team_id: UUID | None

    def to_dict(self) -> SituationBoardDrillDownDict:
        """Serialize the schedule drill-down using exact wire camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase drill-down dictionary.
        """
        result = SituationBoardDrillDownDict(
            target=SituationBoardDrillDownTargetEnum.SCHEDULE.value,
            dagRunId=None,
            organizationId=optional_uuid(value=self.organization_id),
            teamId=optional_uuid(value=self.team_id),
            decisionId=None,
            missionId=None,
            discussionSessionId=None,
            scheduleId=self.schedule_id,
        )
        return result


type SituationBoardDrillDownDto = (
    DagRunDrillDownDto
    | GovernanceDrillDownDto
    | DecisionInboxDrillDownDto
    | MissionDrillDownDto
    | DiscussionDrillDownDto
    | ScheduleDrillDownDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class BackendSituationBoardItemDto:
    """Immutable Situation Board item returned by Orchestration B7."""

    item_id: str
    kind: BackendSituationBoardItemKindEnum
    bucket: SituationBoardBucketEnum
    wait_reason: SituationBoardWaitReasonEnum
    title: str
    state_label: str
    status_detail: str | None
    team_id: UUID | None
    team_name: str | None
    organization_id: UUID | None
    subject_id: str
    artifact_hint: str | None
    started_at_ms: TimestampMs
    waiting_owner_since_ms: TimestampMs | None
    last_activity_at_ms: TimestampMs
    next_deadline_at_ms: TimestampMs | None
    drill_down: SituationBoardDrillDownDto

    def to_dict(self) -> BackendSituationBoardItemDict:
        """Serialize the backend B7 Situation Board item using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase backend Situation Board item dictionary.
        """
        result = BackendSituationBoardItemDict(
            itemId=self.item_id,
            kind=self.kind.value,
            bucket=self.bucket.value,
            waitReason=self.wait_reason.value,
            title=self.title,
            stateLabel=self.state_label,
            statusDetail=self.status_detail,
            teamId=optional_uuid(value=self.team_id),
            teamName=self.team_name,
            organizationId=optional_uuid(value=self.organization_id),
            subjectId=self.subject_id,
            artifactHint=self.artifact_hint,
            startedAtMs=self.started_at_ms,
            waitingOwnerSinceMs=self.waiting_owner_since_ms,
            lastActivityAtMs=self.last_activity_at_ms,
            nextDeadlineAtMs=self.next_deadline_at_ms,
            drillDown=self.drill_down.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewaySituationBoardItemDto:
    """Immutable Situation Board item returned by Gateway G7."""

    item_id: str
    kind: GatewaySituationBoardItemKindEnum
    bucket: SituationBoardBucketEnum
    wait_reason: SituationBoardWaitReasonEnum
    title: str
    state_label: str
    status_detail: str | None
    team_id: UUID | None
    team_name: str | None
    organization_id: UUID | None
    subject_id: str
    artifact_hint: str | None
    started_at_ms: TimestampMs
    waiting_owner_since_ms: TimestampMs | None
    last_activity_at_ms: TimestampMs
    next_deadline_at_ms: TimestampMs | None
    drill_down: SituationBoardDrillDownDto

    def to_dict(self) -> GatewaySituationBoardItemDict:
        """Serialize the Gateway G7 Situation Board item using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase Gateway Situation Board item dictionary.
        """
        result = GatewaySituationBoardItemDict(
            itemId=self.item_id,
            kind=self.kind.value,
            bucket=self.bucket.value,
            waitReason=self.wait_reason.value,
            title=self.title,
            stateLabel=self.state_label,
            statusDetail=self.status_detail,
            teamId=optional_uuid(value=self.team_id),
            teamName=self.team_name,
            organizationId=optional_uuid(value=self.organization_id),
            subjectId=self.subject_id,
            artifactHint=self.artifact_hint,
            startedAtMs=self.started_at_ms,
            waitingOwnerSinceMs=self.waiting_owner_since_ms,
            lastActivityAtMs=self.last_activity_at_ms,
            nextDeadlineAtMs=self.next_deadline_at_ms,
            drillDown=self.drill_down.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class BackendSituationBoardUpcomingItemDto:
    """Immutable upcoming deadline returned by Orchestration B7."""

    event_id: str
    kind: BackendSituationBoardUpcomingKindEnum
    title: str
    due_at_ms: TimestampMs
    team_id: UUID | None
    team_name: str | None
    item_id: str | None

    def to_dict(self) -> BackendSituationBoardUpcomingItemDict:
        """Serialize the backend B7 upcoming deadline using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase backend upcoming item dictionary.
        """
        result = BackendSituationBoardUpcomingItemDict(
            eventId=self.event_id,
            kind=self.kind.value,
            title=self.title,
            dueAtMs=self.due_at_ms,
            teamId=optional_uuid(value=self.team_id),
            teamName=self.team_name,
            itemId=self.item_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewaySituationBoardUpcomingItemDto:
    """Immutable upcoming event returned by Gateway G7."""

    event_id: str
    kind: GatewaySituationBoardUpcomingKindEnum
    title: str
    due_at_ms: TimestampMs
    team_id: UUID | None
    team_name: str | None
    item_id: str | None

    def to_dict(self) -> GatewaySituationBoardUpcomingItemDict:
        """Serialize the Gateway G7 upcoming event using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase Gateway upcoming item dictionary.
        """
        result = GatewaySituationBoardUpcomingItemDict(
            eventId=self.event_id,
            kind=self.kind.value,
            title=self.title,
            dueAtMs=self.due_at_ms,
            teamId=optional_uuid(value=self.team_id),
            teamName=self.team_name,
            itemId=self.item_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceSituationBoardResponseDto:
    """Immutable backend B7 workspace Situation Board response."""

    workspace_id: UUID
    organization_id: UUID | None
    organization_name: str | None
    generated_at_ms: TimestampMs
    counts: SituationBoardBucketCountsDto
    items: tuple[BackendSituationBoardItemDto, ...]
    upcoming: tuple[BackendSituationBoardUpcomingItemDto, ...]

    def to_dict(self) -> WorkspaceSituationBoardResponseDict:
        """Serialize the backend B7 workspace Situation Board using camelCase wire keys.

        Args:
            None.
        Return:
            Complete camelCase workspace Situation Board response dictionary.
        """
        result = WorkspaceSituationBoardResponseDict(
            workspaceId=str(self.workspace_id),
            organizationId=optional_uuid(value=self.organization_id),
            organizationName=self.organization_name,
            generatedAtMs=self.generated_at_ms,
            counts=self.counts.to_dict(),
            items=[item.to_dict() for item in self.items],
            upcoming=[event.to_dict() for event in self.upcoming],
        )
        return result
