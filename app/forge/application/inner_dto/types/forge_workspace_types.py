"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from uuid import UUID

from typing_extensions import TypedDict

from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    LocationStateEnum,
)


class ForgeLocationListPayloadDict(TypedDict, total=True, closed=True):
    """Empty location.list Source payload."""


class ForgeLocationEntryDict(TypedDict, total=True, closed=True):
    """One exact registered Location result."""

    location_id: UUID
    display_name: str
    revision: Int64
    state: LocationStateEnum


class ForgeLocationListResultDict(TypedDict, total=True, closed=True):
    """Location list result envelope payload."""

    entries: list[ForgeLocationEntryDict]


class ForgeWorkspaceEntryDict(TypedDict, total=True, closed=True):
    """One Workspace entry of the scope snapshot."""

    locator: str
    display_name: str
    workspace_id: UUID
    workspace_revision: Int64


class ForgeWorkspaceListResultDict(TypedDict, total=True, closed=True):
    """Workspace scope snapshot result payload."""

    entries: list[ForgeWorkspaceEntryDict]
