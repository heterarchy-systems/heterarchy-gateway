"""Closed wire dictionaries owned by Forge workspace.inventory and workspace.find."""

from typing import Literal
from uuid import UUID

from typing_extensions import TypedDict

from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import WorkspaceInventoryEntryStatusEnum


class ForgeWorkspaceInventoryPayloadDict(TypedDict, total=True, closed=True):
    """Source payload for reading workspace inventory under a Location revision."""

    location_id: str
    expected_revision: Int64


class ForgeRegisteredWorkspaceDetailsDict(TypedDict, total=True, closed=True):
    """Registered workspace details dictionary including base64url root path."""

    workspace_id: UUID
    workspace_revision: Int64
    location_id: UUID
    root_path_base64: str
    root_fingerprint: str
    created_at_ms: Int64
    updated_at_ms: Int64


class ForgeRegisteredInventoryEntryDict(TypedDict, total=True, closed=True):
    """Registered workspace inventory entry dictionary."""

    status: Literal[WorkspaceInventoryEntryStatusEnum.REGISTERED]
    locator: str
    workspace: ForgeRegisteredWorkspaceDetailsDict
    display_name: str


class ForgeUnavailableInventoryEntryDict(TypedDict, total=True, closed=True):
    """Unavailable workspace inventory entry dictionary."""

    status: Literal[WorkspaceInventoryEntryStatusEnum.UNAVAILABLE]
    locator: str
    reason: str
    known_workspace_id: UUID | None


type ForgeWorkspaceInventoryEntryDict = (
    ForgeRegisteredInventoryEntryDict | ForgeUnavailableInventoryEntryDict
)


class ForgeWorkspaceInventoryResultDict(TypedDict, total=True, closed=True):
    """Complete workspace.inventory result dictionary."""

    location_id: UUID
    location_revision: Int64
    entries: list[ForgeWorkspaceInventoryEntryDict]


class ForgeWorkspaceFindPayloadDict(TypedDict, total=True, closed=True):
    """Source payload for finding one workspace by identity."""

    workspace_id: str


class ForgeWorkspaceFindResultDict(TypedDict, total=True, closed=True):
    """Complete workspace.find result dictionary holding exactly one entry."""

    location_id: UUID
    location_revision: Int64
    entries: list[ForgeRegisteredInventoryEntryDict]
