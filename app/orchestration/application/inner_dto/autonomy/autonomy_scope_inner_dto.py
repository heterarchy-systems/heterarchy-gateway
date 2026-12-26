"""Immutable DTO for the Workspace scope a DAG launch names."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceQueryScopeDto:
    """Immutable Workspace scope command data."""

    workspace_id: UUID
    location_id: UUID
    location_revision: PositiveInt64
    workspace_revision: PositiveInt64
    locator: str

    def to_dict(self) -> WorkspaceQueryScopeDict:
        """Serialize the scope using upstream camelCase wire keys.

        Args:
            None.
        Return:
            Complete Workspace scope dictionary.
        """
        result = WorkspaceQueryScopeDict(
            workspaceId=str(self.workspace_id),
            locationId=str(self.location_id),
            locationRevision=self.location_revision,
            workspaceRevision=self.workspace_revision,
            locator=self.locator,
        )
        return result
