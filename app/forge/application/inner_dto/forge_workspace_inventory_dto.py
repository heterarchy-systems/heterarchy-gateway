"""Immutable DTO mappings for Forge workspace.inventory commands."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeRegisteredInventoryEntryDict,
    ForgeRegisteredWorkspaceDetailsDict,
    ForgeUnavailableInventoryEntryDict,
    ForgeWorkspaceInventoryEntryDict,
    ForgeWorkspaceInventoryPayloadDict,
    ForgeWorkspaceInventoryResultDict,
)
from app.forge.schema.types.forge_types import Int64
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeRegisteredInventoryEntry,
    ForgeRegisteredWorkspaceDetails,
    ForgeUnavailableInventoryEntry,
    ForgeWorkspaceInventoryEntry,
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryResult,
)
from app.shared.ingredient_element.forge.forge_enums import WorkspaceInventoryEntryStatusEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWorkspaceInventoryCommandDto:
    """Immutable command payload for workspace.inventory."""

    location_id: UUID
    expected_revision: Int64

    @classmethod
    def from_payload(
        cls, payload: ForgeWorkspaceInventoryPayload
    ) -> ForgeWorkspaceInventoryCommandDto:
        """Build a workspace.inventory command from its validated public payload.

        Args:
            payload: Strict workspace.inventory operation payload.
        Return:
            Immutable workspace.inventory command DTO.
        """
        result = cls(
            location_id=payload.location_id,
            expected_revision=payload.expected_revision,
        )
        return result

    def to_dict(self) -> ForgeWorkspaceInventoryPayloadDict:
        """Serialize the exact workspace.inventory Source payload.

        Args:
            None.
        Return:
            Typed workspace.inventory operation payload.
        """
        result = ForgeWorkspaceInventoryPayloadDict(
            location_id=str(self.location_id),
            expected_revision=self.expected_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeRegisteredWorkspaceDetailsDto:
    """Immutable registered Workspace details including base64url root path."""

    workspace_id: UUID
    workspace_revision: Int64
    location_id: UUID
    root_path_base64: str
    root_fingerprint: str
    created_at_ms: Int64
    updated_at_ms: Int64

    @classmethod
    def from_schema(
        cls,
        details: ForgeRegisteredWorkspaceDetails,
    ) -> ForgeRegisteredWorkspaceDetailsDto:
        """Convert validated workspace details to an immutable DTO.

        Args:
            details: Validated registered workspace schema.
        Return:
            Immutable workspace details DTO.
        """
        result = cls(
            workspace_id=details.workspace_id,
            workspace_revision=details.workspace_revision,
            location_id=details.location_id,
            root_path_base64=details.root_path_base64,
            root_fingerprint=details.root_fingerprint,
            created_at_ms=details.created_at_ms,
            updated_at_ms=details.updated_at_ms,
        )
        return result

    def to_dict(self) -> ForgeRegisteredWorkspaceDetailsDict:
        """Serialize exact registered workspace fields.

        Args:
            None.
        Return:
            Closed workspace details dictionary.
        """
        result = ForgeRegisteredWorkspaceDetailsDict(
            workspace_id=self.workspace_id,
            workspace_revision=self.workspace_revision,
            location_id=self.location_id,
            root_path_base64=self.root_path_base64,
            root_fingerprint=self.root_fingerprint,
            created_at_ms=self.created_at_ms,
            updated_at_ms=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeRegisteredInventoryEntryDto:
    """Immutable registered workspace inventory entry."""

    status: Literal[WorkspaceInventoryEntryStatusEnum.REGISTERED]
    locator: str
    workspace: ForgeRegisteredWorkspaceDetailsDto
    display_name: str

    @classmethod
    def from_schema(cls, entry: ForgeRegisteredInventoryEntry) -> ForgeRegisteredInventoryEntryDto:
        """Convert a validated registered inventory entry to an immutable DTO.

        Args:
            entry: Validated registered inventory schema.
        Return:
            Immutable registered inventory entry DTO.
        """
        status_value: Literal[WorkspaceInventoryEntryStatusEnum.REGISTERED] = (
            WorkspaceInventoryEntryStatusEnum.REGISTERED
        )
        result = cls(
            status=status_value,
            locator=entry.locator,
            workspace=ForgeRegisteredWorkspaceDetailsDto.from_schema(details=entry.workspace),
            display_name=entry.display_name,
        )
        return result

    def to_dict(self) -> ForgeRegisteredInventoryEntryDict:
        """Serialize registered inventory entry fields.

        Args:
            None.
        Return:
            Closed registered inventory entry dictionary.
        """
        result = ForgeRegisteredInventoryEntryDict(
            status=self.status,
            locator=self.locator,
            workspace=self.workspace.to_dict(),
            display_name=self.display_name,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeUnavailableInventoryEntryDto:
    """Immutable unavailable workspace inventory entry."""

    status: Literal[WorkspaceInventoryEntryStatusEnum.UNAVAILABLE]
    locator: str
    reason: str
    known_workspace_id: UUID | None

    @classmethod
    def from_schema(
        cls,
        entry: ForgeUnavailableInventoryEntry,
    ) -> ForgeUnavailableInventoryEntryDto:
        """Convert a validated unavailable inventory entry to an immutable DTO.

        Args:
            entry: Validated unavailable inventory schema.
        Return:
            Immutable unavailable inventory entry DTO.
        """
        status_value: Literal[WorkspaceInventoryEntryStatusEnum.UNAVAILABLE] = (
            WorkspaceInventoryEntryStatusEnum.UNAVAILABLE
        )
        result = cls(
            status=status_value,
            locator=entry.locator,
            reason=entry.reason,
            known_workspace_id=entry.known_workspace_id,
        )
        return result

    def to_dict(self) -> ForgeUnavailableInventoryEntryDict:
        """Serialize unavailable inventory entry fields.

        Args:
            None.
        Return:
            Closed unavailable inventory entry dictionary.
        """
        result = ForgeUnavailableInventoryEntryDict(
            status=self.status,
            locator=self.locator,
            reason=self.reason,
            known_workspace_id=self.known_workspace_id,
        )
        return result


type ForgeWorkspaceInventoryEntryDto = (
    ForgeRegisteredInventoryEntryDto | ForgeUnavailableInventoryEntryDto
)


def _entry_dto_from_schema(entry: ForgeWorkspaceInventoryEntry) -> ForgeWorkspaceInventoryEntryDto:
    """Convert one union inventory entry to its immutable DTO.

    Args:
        entry: Validated registered or unavailable inventory entry.
    Return:
        Corresponding immutable inventory entry DTO.
    """
    if isinstance(entry, ForgeRegisteredInventoryEntry):
        result: ForgeWorkspaceInventoryEntryDto = ForgeRegisteredInventoryEntryDto.from_schema(
            entry=entry
        )
        return result
    result = ForgeUnavailableInventoryEntryDto.from_schema(entry=entry)
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWorkspaceInventoryResultDto:
    """Immutable collection returned by workspace.inventory."""

    location_id: UUID
    location_revision: Int64
    entries: tuple[ForgeWorkspaceInventoryEntryDto, ...]

    @classmethod
    def from_schema(
        cls,
        result_schema: ForgeWorkspaceInventoryResult,
    ) -> ForgeWorkspaceInventoryResultDto:
        """Convert a validated workspace.inventory result and all entries.

        Args:
            result_schema: Validated workspace.inventory result payload.
        Return:
            Immutable workspace inventory result DTO.
        """
        entries = tuple(_entry_dto_from_schema(entry=entry) for entry in result_schema.entries)
        result = cls(
            location_id=result_schema.location_id,
            location_revision=result_schema.location_revision,
            entries=entries,
        )
        return result

    def to_dict(self) -> ForgeWorkspaceInventoryResultDict:
        """Serialize the typed workspace.inventory result payload.

        Args:
            None.
        Return:
            Typed workspace inventory result dictionary.
        """
        serialized_entries: list[ForgeWorkspaceInventoryEntryDict] = [
            entry.to_dict() for entry in self.entries
        ]
        result = ForgeWorkspaceInventoryResultDict(
            location_id=self.location_id,
            location_revision=self.location_revision,
            entries=serialized_entries,
        )
        return result
