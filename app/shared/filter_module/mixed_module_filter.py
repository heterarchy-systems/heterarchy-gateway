"""Strict query filter for the Mixed workspace-skills route."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.mixed_enums import (
    WorkspaceSkillsQueryKeyEnum,
)
from app.shared.types.wire_scalar_types import WireUUID


class MixedWorkspaceSkillsFilter(BaseFilter):
    """Optional Workspace selector for reading workspace-local and global skills."""

    workspace_id: Annotated[
        WireUUID | None,
        Field(
            alias=WorkspaceSkillsQueryKeyEnum.WORKSPACE_ID.value,
            description="Optional Forge Workspace UUID used to resolve project-local skills.",
        ),
    ] = None
