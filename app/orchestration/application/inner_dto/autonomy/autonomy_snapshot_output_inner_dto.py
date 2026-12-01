"""Immutable DTOs for verified snapshot output-stream catch-up and events."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.types.autonomy.autonomy_snapshot_output_types import (
    SnapshotOutputCompletedEventDict,
    SnapshotOutputDeltaEventDict,
    SnapshotOutputPrefixEventDict,
)
from app.orchestration.schema.types.autonomy_types import SignedInt32
from app.orchestration.schema.types.orchestration_types import UInt64
from app.shared.ingredient_element.orchestration.autonomy_enums import LaunchLedgerStatusEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedExecutionSnapshotDto:
    """Verified upstream execution snapshot identity and durable launch-ledger state."""

    snapshot_id: UUID
    workspace_id: UUID
    status: LaunchLedgerStatusEnum
    exit_code: SignedInt32 | None


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotOutputPrefixEventDto:
    """Immutable catch-up prefix event payload."""

    snapshot_id: UUID
    workspace_id: UUID
    offset: UInt64
    text: str
    status: LaunchLedgerStatusEnum

    def to_dict(self) -> SnapshotOutputPrefixEventDict:
        """Serialize catch-up prefix fields using exact wire names.

        Args:
            None.
        Return:
            Closed prefix event dictionary.
        """
        result = SnapshotOutputPrefixEventDict(
            snapshotId=str(self.snapshot_id),
            workspaceId=str(self.workspace_id),
            offset=self.offset,
            text=self.text,
            status=self.status,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotOutputDeltaEventDto:
    """Immutable incremental delta output event payload."""

    snapshot_id: UUID
    offset: UInt64
    chunk: str

    def to_dict(self) -> SnapshotOutputDeltaEventDict:
        """Serialize incremental delta fields using exact wire names.

        Args:
            None.
        Return:
            Closed delta event dictionary.
        """
        result = SnapshotOutputDeltaEventDict(
            snapshotId=str(self.snapshot_id),
            offset=self.offset,
            chunk=self.chunk,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotOutputCompletedEventDto:
    """Immutable terminal completion event payload."""

    snapshot_id: UUID
    total_bytes: UInt64
    status: LaunchLedgerStatusEnum
    exit_code: SignedInt32 | None

    def to_dict(self) -> SnapshotOutputCompletedEventDict:
        """Serialize completion event fields using exact wire names.

        Args:
            None.
        Return:
            Closed completion event dictionary.
        """
        result = SnapshotOutputCompletedEventDict(
            snapshotId=str(self.snapshot_id),
            totalBytes=self.total_bytes,
            status=self.status,
            exitCode=self.exit_code,
        )
        return result
