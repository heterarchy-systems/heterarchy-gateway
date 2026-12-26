"""Closed wire dictionaries owned by Forge location.remove internal DTOs."""

from typing import Literal

from typing_extensions import TypedDict

from app.forge.application.inner_dto.types.forge_workspace_types import ForgeLocationEntryDict
from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import ForgeLocationRemovalCleanupEnum


class ForgeLocationRemoveModeListOnlyDict(TypedDict, total=True, closed=True):
    """List-only location.remove mode wire object."""

    kind: Literal["list_only"]


class ForgeLocationRemoveModePurgeMissingDict(TypedDict, total=True, closed=True):
    """Purge-missing location.remove mode wire object."""

    kind: Literal["purge_missing"]


class ForgeLocationRemoveStateAbsentDict(TypedDict, total=True, closed=True):
    """Absent state expectation wire object."""

    kind: Literal["absent"]


class ForgeLocationRemoveStateUninitializedDict(TypedDict, total=True, closed=True):
    """Uninitialized state expectation wire object."""

    kind: Literal["uninitialized"]


class ForgeLocationRemoveStateWorkspaceDict(TypedDict, total=True, closed=True):
    """Workspace state expectation wire object."""

    kind: Literal["workspace"]
    workspace_id: str
    workspace_revision: Int64


type ForgeLocationRemoveStateExpectationDict = (
    ForgeLocationRemoveStateAbsentDict
    | ForgeLocationRemoveStateUninitializedDict
    | ForgeLocationRemoveStateWorkspaceDict
)


class ForgeLocationRemoveModeDeleteStateDict(TypedDict, total=True, closed=True):
    """Delete-state location.remove mode wire object."""

    kind: Literal["delete_state"]
    expected_root_fingerprint: str
    expected_state: ForgeLocationRemoveStateExpectationDict


type ForgeLocationRemoveModeDict = (
    ForgeLocationRemoveModeListOnlyDict
    | ForgeLocationRemoveModeDeleteStateDict
    | ForgeLocationRemoveModePurgeMissingDict
)


class ForgeLocationRemovePayloadDict(TypedDict, total=True, closed=True):
    """Source payload for Forge location.remove."""

    location_id: str
    expected_revision: Int64
    mode: ForgeLocationRemoveModeDict


class ForgeLocationRemoveResultDict(TypedDict, total=True, closed=True):
    """Validated result object returned by Forge location.remove."""

    location: ForgeLocationEntryDict
    cleanup: ForgeLocationRemovalCleanupEnum
    retry_authorized: Literal[False]
    request_equivalence_proven: Literal[False]
