"""Immutable DTOs for the Mixed workspace and global skills catalog."""

from dataclasses import dataclass
from uuid import UUID

from app.mixed_module.application.inner_dto.types.mixed_workspace_skills_types import (
    MixedSkillEntryDict,
    MixedWorkspaceSkillsResponseDict,
)
from app.shared.ingredient_element.gateway.mixed_enums import SkillScopeEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class MixedSkillEntryDto:
    """Immutable secret-free skill metadata discovered from SKILL.md frontmatter."""

    name: str
    description: str
    scope: SkillScopeEnum
    relative_id: str

    def to_dict(self) -> MixedSkillEntryDict:
        """Serialize skill metadata fields using exact public wire names.

        Args:
            None.
        Return:
            Closed skill entry dictionary.
        """
        result = MixedSkillEntryDict(
            name=self.name,
            description=self.description,
            scope=self.scope,
            relativeId=self.relative_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class MixedWorkspaceSkillsResponseDto:
    """Immutable catalog result for discovered workspace, global, and plugin skills."""

    workspace_id: UUID | None
    skills: tuple[MixedSkillEntryDto, ...]
    truncated: bool

    def to_dict(self) -> MixedWorkspaceSkillsResponseDict:
        """Serialize the complete skills catalog response.

        Args:
            None.
        Return:
            Closed workspace skills catalog dictionary.
        """
        result = MixedWorkspaceSkillsResponseDict(
            workspaceId=str(self.workspace_id) if self.workspace_id is not None else None,
            skills=[entry.to_dict() for entry in self.skills],
            truncated=self.truncated,
        )
        return result
