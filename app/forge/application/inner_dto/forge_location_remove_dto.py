"""Immutable DTO mappings for Forge location.remove commands and responses."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.forge.application.inner_dto.forge_workspace_dto import ForgeLocationEntryDto
from app.forge.application.inner_dto.types.forge_location_remove_types import (
    ForgeLocationRemoveModeDeleteStateDict,
    ForgeLocationRemoveModeDict,
    ForgeLocationRemoveModeListOnlyDict,
    ForgeLocationRemoveModePurgeMissingDict,
    ForgeLocationRemovePayloadDict,
    ForgeLocationRemoveResultDict,
    ForgeLocationRemoveStateAbsentDict,
    ForgeLocationRemoveStateExpectationDict,
    ForgeLocationRemoveStateUninitializedDict,
    ForgeLocationRemoveStateWorkspaceDict,
)
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationRemoveModeDeleteState,
    ForgeLocationRemoveModeListOnly,
    ForgeLocationRemoveModePurgeMissing,
    ForgeLocationRemovePayload,
    ForgeLocationRemoveResult,
    ForgeLocationRemoveStateAbsent,
    ForgeLocationRemoveStateUninitialized,
    ForgeLocationRemoveStateWorkspace,
)
from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import ForgeLocationRemovalCleanupEnum


def _serialize_expected_state(
    *,
    state: (
        ForgeLocationRemoveStateAbsent
        | ForgeLocationRemoveStateUninitialized
        | ForgeLocationRemoveStateWorkspace
    ),
) -> ForgeLocationRemoveStateExpectationDict:
    """Serialize one validated removal state expectation into its closed wire dict.

    Args:
        state: Validated state expectation variant.
    Return:
        Closed Forge removal state expectation dictionary.
    """
    if isinstance(state, ForgeLocationRemoveStateAbsent):
        result: ForgeLocationRemoveStateExpectationDict = ForgeLocationRemoveStateAbsentDict(
            kind="absent"
        )
    elif isinstance(state, ForgeLocationRemoveStateUninitialized):
        result = ForgeLocationRemoveStateUninitializedDict(kind="uninitialized")
    else:
        result = ForgeLocationRemoveStateWorkspaceDict(
            kind="workspace",
            workspace_id=str(state.workspace_id),
            workspace_revision=state.workspace_revision,
        )
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocationRemoveCommandDto:
    """Immutable command payload for Forge location.remove."""

    location_id: UUID
    expected_revision: Int64
    mode: (
        ForgeLocationRemoveModeListOnly
        | ForgeLocationRemoveModeDeleteState
        | ForgeLocationRemoveModePurgeMissing
    )

    @classmethod
    def from_payload(cls, *, payload: ForgeLocationRemovePayload) -> ForgeLocationRemoveCommandDto:
        """Build a location.remove command DTO from its validated payload.

        Args:
            payload: Strict location.remove payload.
        Return:
            Immutable ForgeLocationRemoveCommandDto.
        """
        result = cls(
            location_id=payload.location_id,
            expected_revision=payload.expected_revision,
            mode=payload.mode,
        )
        return result

    def to_dict(self) -> ForgeLocationRemovePayloadDict:
        """Serialize the exact location.remove Source payload.

        Args:
            None.
        Return:
            Closed Forge location.remove payload dictionary.
        """
        if isinstance(self.mode, ForgeLocationRemoveModeListOnly):
            mode_wire: ForgeLocationRemoveModeDict = ForgeLocationRemoveModeListOnlyDict(
                kind="list_only"
            )
        elif isinstance(self.mode, ForgeLocationRemoveModePurgeMissing):
            mode_wire = ForgeLocationRemoveModePurgeMissingDict(kind="purge_missing")
        else:
            mode_wire = ForgeLocationRemoveModeDeleteStateDict(
                kind="delete_state",
                expected_root_fingerprint=self.mode.expected_root_fingerprint,
                expected_state=_serialize_expected_state(state=self.mode.expected_state),
            )
        result = ForgeLocationRemovePayloadDict(
            location_id=str(self.location_id),
            expected_revision=self.expected_revision,
            mode=mode_wire,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocationRemoveResultDto:
    """Immutable result returned by Forge location.remove."""

    location: ForgeLocationEntryDto
    cleanup: ForgeLocationRemovalCleanupEnum
    retry_authorized: Literal[False]
    request_equivalence_proven: Literal[False]

    @classmethod
    def from_schema(
        cls, *, result_schema: ForgeLocationRemoveResult
    ) -> ForgeLocationRemoveResultDto:
        """Convert the validated location.remove result into its immutable DTO.

        Args:
            result_schema: Validated Forge location.remove result object.
        Return:
            Immutable ForgeLocationRemoveResultDto.
        """
        result = cls(
            location=ForgeLocationEntryDto.from_schema(entry=result_schema.location),
            cleanup=ForgeLocationRemovalCleanupEnum(result_schema.cleanup),
            retry_authorized=result_schema.retry_authorized,
            request_equivalence_proven=result_schema.request_equivalence_proven,
        )
        return result

    def to_dict(self) -> ForgeLocationRemoveResultDict:
        """Serialize the validated location.remove result payload.

        Args:
            None.
        Return:
            Closed Forge location.remove result dictionary.
        """
        result = ForgeLocationRemoveResultDict(
            location=self.location.to_dict(),
            cleanup=self.cleanup,
            retry_authorized=self.retry_authorized,
            request_equivalence_proven=self.request_equivalence_proven,
        )
        return result
