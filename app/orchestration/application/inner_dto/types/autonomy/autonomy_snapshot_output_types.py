"""Closed wire dictionaries owned by execution-snapshot output-stream DTOs."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.autonomy_types import SignedInt32
from app.orchestration.schema.types.orchestration_types import UInt64
from app.shared.ingredient_element.orchestration.autonomy_enums import LaunchLedgerStatusEnum


class SnapshotOutputPrefixEventDict(TypedDict, total=True, closed=True):
    """Closed SSE data object emitted for ``event: snapshot_prefix``."""

    snapshotId: str
    workspaceId: str
    offset: UInt64
    text: str
    status: LaunchLedgerStatusEnum


class SnapshotOutputDeltaEventDict(TypedDict, total=True, closed=True):
    """Closed SSE data object emitted for ``event: delta``."""

    snapshotId: str
    offset: UInt64
    chunk: str


class SnapshotOutputCompletedEventDict(TypedDict, total=True, closed=True):
    """Closed SSE data object emitted for ``event: completed``."""

    snapshotId: str
    totalBytes: UInt64
    status: LaunchLedgerStatusEnum
    exitCode: SignedInt32 | None


type SnapshotOutputEventDict = (
    SnapshotOutputPrefixEventDict | SnapshotOutputDeltaEventDict | SnapshotOutputCompletedEventDict
)
