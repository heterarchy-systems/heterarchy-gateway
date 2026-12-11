"""Immutable DTOs for the global open owner-decision Inbox (B6 and G6)."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationOwnerDecisionDto,
)
from app.orchestration.application.inner_dto.organization.organization_governance_recall_inner_dto import (
    OrganizationGovernanceNamedActorDto,
    OrganizationRecallReviewDto,
    optional_uuid,
)
from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationDto,
)
from app.orchestration.application.inner_dto.organization.organization_orchestrator_record_inner_dto import (
    OrchestratorDecisionDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_owner_decision_inbox_types import (
    OpenOwnerDecisionItemDict,
    OpenOwnerDecisionsResponseDict,
    ProjectOpenDecisionCountDict,
)
from app.orchestration.schema.types.organization_types import NonNegativeOrganizationCount


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenOwnerDecisionItemDto:
    """Immutable open owner decision item from backend B6."""

    organization: OrganizationDto
    team_id: UUID | None
    team_name: str | None
    team_decision: OrganizationOwnerDecisionDto | None
    review: OrganizationRecallReviewDto | None
    leader: OrganizationGovernanceNamedActorDto | None
    orchestrator_decision: OrchestratorDecisionDto | None

    def to_dict(self) -> OpenOwnerDecisionItemDict:
        """Serialize the open owner decision item using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase open owner decision item dictionary.
        """
        result = OpenOwnerDecisionItemDict(
            organization=self.organization.to_dict(),
            teamId=optional_uuid(value=self.team_id),
            teamName=self.team_name,
            teamDecision=self.team_decision.to_dict() if self.team_decision is not None else None,
            review=self.review.to_dict() if self.review is not None else None,
            leader=self.leader.to_dict() if self.leader is not None else None,
            orchestratorDecision=self.orchestrator_decision.to_dict()
            if self.orchestrator_decision is not None
            else None,
        )
        return result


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
