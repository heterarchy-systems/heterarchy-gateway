"""Closed camelCase wire dictionaries for the global open owner-decision Inbox (B6 and G6)."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_native_governance_recall_types import (
    OrganizationGovernanceNamedActorDict,
    OrganizationRecallReviewDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_governance_types import (
    OrganizationOwnerDecisionDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_orchestrator_record_types import (
    OrchestratorDecisionDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationDict,
)
from app.orchestration.schema.types.organization_types import NonNegativeOrganizationCount
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleOccurrenceStatusEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunEscalationReasonCodeEnum,
    EscalationLifecycleStatusEnum,
)


class OpenOwnerDecisionItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend B6 open owner decision item dictionary."""

    organization: OrganizationDict
    teamId: str | None
    teamName: str | None
    teamDecision: OrganizationOwnerDecisionDict | None
    review: OrganizationRecallReviewDict | None
    leader: OrganizationGovernanceNamedActorDict | None
    orchestratorDecision: OrchestratorDecisionDict | None


class OpenOwnerDecisionsResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend B6 open owner decisions response dictionary."""

    decisions: list[OpenOwnerDecisionItemDict]


class ProjectOpenDecisionCountDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway per-project open decision and schedule attention counts."""

    projectId: str
    workspaceId: str
    openDecisionCount: NonNegativeOrganizationCount
    scheduleAttentionCount: NonNegativeOrganizationCount


class GatewayOpenOwnerDecisionItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway open owner decision item dictionary."""

    projectId: str | None
    projectName: str | None
    organization: OrganizationDict
    teamId: str | None
    teamName: str | None
    teamDecision: OrganizationOwnerDecisionDict | None
    review: OrganizationRecallReviewDict | None
    leader: OrganizationGovernanceNamedActorDict | None
    orchestratorDecision: OrchestratorDecisionDict | None


class OpenDagRunEscalationItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend internal open DAG-run escalation dictionary."""

    workspaceId: str
    dagRunId: str
    escalationId: str
    reasonCode: DagRunEscalationReasonCodeEnum
    lifecycleStatus: EscalationLifecycleStatusEnum
    summary: str
    failedMemberIds: list[str]
    openedAtMs: int
    resolvedAtMs: int | None
    resolvedBy: str | None


class OpenDagRunEscalationsResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase backend internal open DAG-run escalations response."""

    escalations: list[OpenDagRunEscalationItemDict]


class GatewayOpenDagRunEscalationItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway open DAG-run escalation item dictionary."""

    projectId: str | None
    projectName: str | None
    workspaceId: str
    dagRunId: str
    escalationId: str
    reasonCode: DagRunEscalationReasonCodeEnum
    lifecycleStatus: EscalationLifecycleStatusEnum
    summary: str
    failedMemberIds: list[str]
    openedAtMs: int
    resolvedAtMs: int | None
    resolvedBy: str | None


class GatewayOpenScheduleCircuitItemDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway open schedule circuit or dead-man alert item dictionary."""

    projectId: str | None
    projectName: str | None
    scheduleId: str
    title: str
    workspaceId: str | None
    circuitOpenAtMs: int | None
    consecutiveFailures: NonNegativeOrganizationCount
    consecutiveDegradedCount: NonNegativeOrganizationCount
    maxConsecutiveFailures: NonNegativeOrganizationCount
    deadmanAlertedAtMs: int | None
    lastRunStatus: str | None
    blockingOccurrenceId: str | None
    blockingOccurrenceStatus: ScheduleOccurrenceStatusEnum | None
    blockingExecutionId: str | None


class OwnerDecisionInboxResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway G6 owner decision inbox response dictionary."""

    totalCount: NonNegativeOrganizationCount
    byProject: list[ProjectOpenDecisionCountDict]
    decisions: list[GatewayOpenOwnerDecisionItemDict]
    dagRunEscalations: list[GatewayOpenDagRunEscalationItemDict]
    scheduleCircuits: list[GatewayOpenScheduleCircuitItemDict]
