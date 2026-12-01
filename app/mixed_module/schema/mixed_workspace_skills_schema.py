"""Strict response contracts for the read-only Mixed workspace/global skills catalog."""

from typing import Annotated

from pydantic import Field

from app.mixed_module.schema.types.mixed_types import SkillScope
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID


class MixedSkillEntrySchema(StrictSchemaModel):
    """Secret-free SKILL.md frontmatter metadata discovered under an allowed root."""

    name: Annotated[
        str,
        Field(
            description="Skill name parsed strictly from SKILL.md YAML frontmatter.",
            min_length=1,
            max_length=256,
        ),
    ]
    description: Annotated[
        str,
        Field(
            description="Skill description parsed strictly from SKILL.md YAML frontmatter.",
            max_length=1024,
        ),
    ]
    scope: Annotated[
        SkillScope,
        Field(description="Skill discovery origin scope: workspace, global, or plugin."),
    ]
    relative_id: Annotated[
        str,
        Field(
            alias="relativeId",
            description="Safe root-relative POSIX identifier without absolute host path leakage.",
            min_length=1,
            max_length=512,
        ),
    ]


class MixedWorkspaceSkillsResponse(StrictSchemaModel):
    """Read-only bounded catalog of workspace, global, and plugin skills."""

    workspace_id: Annotated[
        WireUUID | None,
        Field(
            alias="workspaceId",
            description="Resolved Forge Workspace UUID, or null when global/plugin only.",
        ),
    ]
    skills: Annotated[
        list[MixedSkillEntrySchema],
        Field(description="Sorted skill metadata entries up to the configured cap."),
    ]
    truncated: Annotated[
        bool,
        Field(description="Whether additional skills existed beyond the maximum skill cap."),
    ]
