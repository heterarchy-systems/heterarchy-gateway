"""Closed request dictionaries for Forge dashboard source reads."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)


class ForgeGoalListRequestDict(TypedDict, total=True, closed=True):
    """Exact camelCase source Goal-list request."""

    scope: WorkspaceQueryScopeDict
    sessionId: str | None
    activityId: str
    limit: int


class ForgeDagProgressRequestDict(TypedDict, total=True, closed=True):
    """Exact camelCase source DAG-progress request."""

    scope: WorkspaceQueryScopeDict
    sessionId: str | None
    activityId: str
    goalId: str
