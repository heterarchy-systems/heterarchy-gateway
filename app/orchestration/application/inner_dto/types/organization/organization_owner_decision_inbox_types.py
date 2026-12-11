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


class OwnerDecisionInboxResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Gateway G6 owner decision inbox response dictionary."""

    totalCount: NonNegativeOrganizationCount
    byProject: list[ProjectOpenDecisionCountDict]
    decisions: list[GatewayOpenOwnerDecisionItemDict]
