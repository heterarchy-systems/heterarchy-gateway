"""Immutable DTOs for the global open owner-decision Inbox (B6 and G6)."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationOwnerDecisionDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceNamedActorDto,
    OrganizationRecallReviewDto,
)
from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationDto,
)
from app.orchestration.application.inner_dto.organization.organization_orchestrator_record_inner_dto import (
    OrchestratorDecisionDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_owner_decision_inbox_types import (
    GatewayOpenScheduleCircuitItemDict,
    OpenDagRunEscalationItemDict,
    OpenDagRunEscalationsResponseDict,
    OpenOwnerDecisionItemDict,
    OpenOwnerDecisionsResponseDict,
    ProjectOpenDecisionCountDict,
)
from app.orchestration.schema.types.organization_types import NonNegativeOrganizationCount
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleOccurrenceStatusEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunEscalationReasonCodeEnum,
    EscalationLifecycleStatusEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamOpenOwnerDecisionItemDto:
    """Immutable OPEN Team owner decision (non-recall) with mandatory non-null team fields."""

    organization: OrganizationDto
    team_id: UUID
    team_name: str
    team_decision: OrganizationOwnerDecisionDto

    def to_dict(self) -> OpenOwnerDecisionItemDict:
        """Serialize the non-recall Team open decision using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open owner decision item dictionary.
        """
        result = OpenOwnerDecisionItemDict(
            organization=self.organization.to_dict(),
            teamId=str(self.team_id),
            teamName=self.team_name,
            teamDecision=self.team_decision.to_dict(),
            review=None,
            leader=None,
            orchestratorDecision=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class RecallReviewOpenOwnerDecisionItemDto:
    """Immutable OPEN Team recall-review decision carrying mandatory review and leader context."""

    organization: OrganizationDto
    team_id: UUID
    team_name: str
    team_decision: OrganizationOwnerDecisionDto
    review: OrganizationRecallReviewDto
    leader: OrganizationGovernanceNamedActorDto

    def to_dict(self) -> OpenOwnerDecisionItemDict:
        """Serialize the Team recall-review open decision using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open owner decision item dictionary.
        """
        result = OpenOwnerDecisionItemDict(
            organization=self.organization.to_dict(),
            teamId=str(self.team_id),
            teamName=self.team_name,
            teamDecision=self.team_decision.to_dict(),
            review=self.review.to_dict(),
            leader=self.leader.to_dict(),
            orchestratorDecision=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrchestratorOpenOwnerDecisionItemDto:
    """Immutable OPEN Orchestrator owner decision with zero unrelated Team fields."""

    organization: OrganizationDto
    orchestrator_decision: OrchestratorDecisionDto

    def to_dict(self) -> OpenOwnerDecisionItemDict:
        """Serialize the Orchestrator open decision using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open owner decision item dictionary.
        """
        result = OpenOwnerDecisionItemDict(
            organization=self.organization.to_dict(),
            teamId=None,
            teamName=None,
            teamDecision=None,
            review=None,
            leader=None,
            orchestratorDecision=self.orchestrator_decision.to_dict(),
        )
        return result


type OpenOwnerDecisionItemDto = (
    TeamOpenOwnerDecisionItemDto
    | RecallReviewOpenOwnerDecisionItemDto
    | OrchestratorOpenOwnerDecisionItemDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsoleProjectBindingDto:
    """Paired non-null Console project identifier and display name bound to a workspace."""

    project_id: str
    project_name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenOwnerDecisionsResponseDto:
    """Immutable backend B6 open owner decisions batch response."""

    decisions: tuple[OpenOwnerDecisionItemDto, ...]

    def to_dict(self) -> OpenOwnerDecisionsResponseDict:
        """Serialize the open owner decisions response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open owner decisions response dictionary.
        """
        result = OpenOwnerDecisionsResponseDict(
            decisions=[item.to_dict() for item in self.decisions],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectOpenDecisionCountDto:
    """Immutable per-project workspace decision count and schedule attention count."""

    project_id: str
    workspace_id: UUID
    open_decision_count: NonNegativeOrganizationCount
    schedule_attention_count: NonNegativeOrganizationCount

    def to_dict(self) -> ProjectOpenDecisionCountDict:
        """Serialize the per-project counts using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase per-project count dictionary.
        """
        result = ProjectOpenDecisionCountDict(
            projectId=self.project_id,
            workspaceId=str(self.workspace_id),
            openDecisionCount=self.open_decision_count,
            scheduleAttentionCount=self.schedule_attention_count,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenDagRunEscalationItemDto:
    """Immutable open DAG-run escalation item from Orchestration."""

    workspace_id: UUID
    dag_run_id: UUID
    escalation_id: UUID
    reason_code: DagRunEscalationReasonCodeEnum
    lifecycle_status: EscalationLifecycleStatusEnum
    summary: str
    failed_member_ids: tuple[UUID, ...]
    opened_at_ms: int
    resolved_at_ms: int | None
    resolved_by: str | None

    def to_dict(self) -> OpenDagRunEscalationItemDict:
        """Serialize the open escalation item using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open DAG-run escalation item dictionary.
        """
        result = OpenDagRunEscalationItemDict(
            workspaceId=str(self.workspace_id),
            dagRunId=str(self.dag_run_id),
            escalationId=str(self.escalation_id),
            reasonCode=self.reason_code,
            lifecycleStatus=self.lifecycle_status,
            summary=self.summary,
            failedMemberIds=[str(member_id) for member_id in self.failed_member_ids],
            openedAtMs=self.opened_at_ms,
            resolvedAtMs=self.resolved_at_ms,
            resolvedBy=self.resolved_by,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenDagRunEscalationsResponseDto:
    """Immutable backend internal open DAG-run escalations batch response."""

    escalations: tuple[OpenDagRunEscalationItemDto, ...]

    def to_dict(self) -> OpenDagRunEscalationsResponseDict:
        """Serialize the open escalations response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open DAG-run escalations response dictionary.
        """
        result = OpenDagRunEscalationsResponseDict(
            escalations=[item.to_dict() for item in self.escalations],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewayOpenScheduleCircuitItemDto:
    """Immutable open schedule circuit item joined with Console project metadata."""

    project_id: str | None
    project_name: str | None
    schedule_id: str
    title: str
    workspace_id: str | None
    circuit_open_at_ms: int | None
    consecutive_failures: NonNegativeOrganizationCount
    consecutive_degraded_count: NonNegativeOrganizationCount
    max_consecutive_failures: NonNegativeOrganizationCount
    deadman_alerted_at_ms: int | None
    last_run_status: str | None
    blocking_occurrence_id: str | None
    blocking_occurrence_status: ScheduleOccurrenceStatusEnum | None
    blocking_execution_id: str | None

    def to_dict(self) -> GatewayOpenScheduleCircuitItemDict:
        """Serialize the open schedule circuit item using camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open schedule circuit item dictionary.
        """
        result = GatewayOpenScheduleCircuitItemDict(
            projectId=self.project_id,
            projectName=self.project_name,
            scheduleId=self.schedule_id,
            title=self.title,
            workspaceId=self.workspace_id,
            circuitOpenAtMs=self.circuit_open_at_ms,
            consecutiveFailures=self.consecutive_failures,
            consecutiveDegradedCount=self.consecutive_degraded_count,
            maxConsecutiveFailures=self.max_consecutive_failures,
            deadmanAlertedAtMs=self.deadman_alerted_at_ms,
            lastRunStatus=self.last_run_status,
            blockingOccurrenceId=self.blocking_occurrence_id,
            blockingOccurrenceStatus=self.blocking_occurrence_status,
            blockingExecutionId=self.blocking_execution_id,
        )
        return result
