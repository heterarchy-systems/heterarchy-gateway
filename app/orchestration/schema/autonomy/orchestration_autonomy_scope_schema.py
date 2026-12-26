"""Strict schema for the Workspace scope a DAG launch names."""

from typing import Annotated

from pydantic import Field

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID


class WorkspaceQueryScopeSchema(StrictSchemaModel):
    """Reference one Workspace within a specific Forge revision."""

    workspace_id: Annotated[
        WireUUID,
        Field(description="Workspace identity.", alias="workspaceId"),
    ]
    location_id: Annotated[
        WireUUID,
        Field(description="Parent Forge Location identity.", alias="locationId"),
    ]
    location_revision: Annotated[
        PositiveInt64,
        Field(description="Positive Forge Location revision.", ge=1, alias="locationRevision"),
    ]
    workspace_revision: Annotated[
        PositiveInt64,
        Field(description="Positive Forge Workspace revision.", ge=1, alias="workspaceRevision"),
    ]
    locator: Annotated[
        str,
        Field(description="Forge locator identifying this Workspace revision."),
    ]

    def to_inner_dto(self) -> WorkspaceQueryScopeDto:
        """Convert the validated scope into its immutable DTO.

        Args:
            None.
        Return:
            Immutable Workspace query scope.
        """
        result = WorkspaceQueryScopeDto(
            workspace_id=self.workspace_id,
            location_id=self.location_id,
            location_revision=self.location_revision,
            workspace_revision=self.workspace_revision,
            locator=self.locator,
        )
        return result
