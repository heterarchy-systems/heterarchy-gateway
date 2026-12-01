"""Immutable request DTOs for Forge dashboard reads."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.types.forge_dashboard_types import (
    ForgeDagProgressRequestDict,
    ForgeGoalListRequestDict,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeGoalListRequestDto:
    """One Activity-scoped Forge Goal-list query."""

    scope: WorkspaceQueryScopeDto
    session_id: UUID | None
    activity_id: UUID
    limit: int

    def to_dict(self) -> ForgeGoalListRequestDict:
        """Serialize the validated selector to the Orchestration wire shape.

        Args:
            None.
        Return:
            Exact camelCase request body for the source Goal-list route.
        """
        result = ForgeGoalListRequestDict(
            scope=self.scope.to_dict(),
            sessionId=str(self.session_id) if self.session_id is not None else None,
            activityId=str(self.activity_id),
            limit=self.limit,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagProgressRequestDto:
    """One exact Activity/Goal DAG-progress query."""

    scope: WorkspaceQueryScopeDto
    session_id: UUID | None
    activity_id: UUID
    goal_id: UUID

    def to_dict(self) -> ForgeDagProgressRequestDict:
        """Serialize the validated selector to the Orchestration wire shape.

        Args:
            None.
        Return:
            Exact camelCase request body for the source DAG-progress route.
        """
        result = ForgeDagProgressRequestDict(
            scope=self.scope.to_dict(),
            sessionId=str(self.session_id) if self.session_id is not None else None,
            activityId=str(self.activity_id),
            goalId=str(self.goal_id),
        )
        return result
