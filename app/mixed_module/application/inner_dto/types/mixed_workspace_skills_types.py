"""Closed wire dictionaries owned by Mixed workspace-skills DTOs."""

from typing_extensions import TypedDict

from app.shared.ingredient_element.gateway.mixed_enums import SkillScopeEnum


class MixedSkillEntryDict(TypedDict, total=True, closed=True):
    """Closed skill entry dictionary serialized by MixedWorkspaceSkillsResponse."""

    name: str
    description: str
    scope: SkillScopeEnum
    relativeId: str


class MixedWorkspaceSkillsResponseDict(TypedDict, total=True, closed=True):
    """Closed catalog response dictionary for GET /mixed/workspace-skills."""

    workspaceId: str | None
    skills: list[MixedSkillEntryDict]
    truncated: bool
