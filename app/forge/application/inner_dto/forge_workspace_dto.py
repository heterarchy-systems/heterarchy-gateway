"""Immutable DTO mappings for the Forge location.list command."""

from dataclasses import dataclass
from uuid import UUID

from app.forge.application.inner_dto.types.forge_workspace_types import (
    ForgeLocationEntryDict,
    ForgeLocationListPayloadDict,
    ForgeLocationListResultDict,
)
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationEntry,
    ForgeLocationListResult,
)
from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    LocationStateEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocationListCommandDto:
    """Immutable empty command payload for location.list."""

    def to_dict(self) -> ForgeLocationListPayloadDict:
        """Serialize the empty strict Source payload.

        Args:
            None.
        Return:
            Empty typed location.list payload.
        """
        result: ForgeLocationListPayloadDict = ForgeLocationListPayloadDict()
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocationEntryDto:
    """Immutable registered Location result."""

    location_id: UUID
    display_name: str
    revision: Int64
    state: LocationStateEnum

    @classmethod
    def from_schema(cls, entry: ForgeLocationEntry) -> ForgeLocationEntryDto:
        """Convert a validated Location result to its immutable DTO.

        Args:
            entry: Validated Forge Location entry.
        Return:
            Immutable Location result DTO.
        """
        result = cls(
            location_id=entry.location_id,
            display_name=entry.display_name,
            revision=entry.revision,
            state=LocationStateEnum(entry.state),
        )
        return result

    def to_dict(self) -> ForgeLocationEntryDict:
        """Serialize the exact Location result fields.

        Args:
            None.
        Return:
            Typed Location result object.
        """
        result: ForgeLocationEntryDict = ForgeLocationEntryDict(
            location_id=self.location_id,
            display_name=self.display_name,
            revision=self.revision,
            state=self.state,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocationListResultDto:
    """Immutable collection returned by location.list."""

    entries: tuple[ForgeLocationEntryDto, ...]

    @classmethod
    def from_schema(cls, result_schema: ForgeLocationListResult) -> ForgeLocationListResultDto:
        """Convert the validated Location result and each nested entry.

        Args:
            result_schema: Validated location.list result payload.
        Return:
            Immutable Location collection DTO.
        """
        entries = tuple(
            ForgeLocationEntryDto.from_schema(entry=entry) for entry in result_schema.entries
        )
        result = cls(entries=entries)
        return result

    def to_dict(self) -> ForgeLocationListResultDict:
        """Serialize the typed location.list result payload.

        Args:
            None.
        Return:
            Typed Location list result.
        """
        result: ForgeLocationListResultDict = ForgeLocationListResultDict(
            entries=[entry.to_dict() for entry in self.entries]
        )
        return result
