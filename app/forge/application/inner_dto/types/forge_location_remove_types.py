"""Closed wire dictionaries owned by Forge location.remove internal DTOs."""

from typing import Literal

from typing_extensions import TypedDict

from app.forge.application.inner_dto.types.forge_workspace_types import ForgeLocationEntryDict
from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeLocationRemovalCleanupEnum,
    ForgeLocationRemovalModeKindEnum,
)


class ForgeLocationRemoveModeListOnlyDict(TypedDict, total=True, closed=True):
    """List-only location.remove mode wire object."""

    kind: Literal[ForgeLocationRemovalModeKindEnum.LIST_ONLY]


class ForgeLocationRemovePayloadDict(TypedDict, total=True, closed=True):
    """Source payload for Forge location.remove."""

    location_id: str
    expected_revision: Int64
    mode: ForgeLocationRemoveModeListOnlyDict


class ForgeLocationRemoveResultDict(TypedDict, total=True, closed=True):
    """Validated result object returned by Forge location.remove."""

    location: ForgeLocationEntryDict
    cleanup: ForgeLocationRemovalCleanupEnum
    retry_authorized: Literal[False]
    request_equivalence_proven: Literal[False]
