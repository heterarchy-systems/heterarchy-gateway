"""Strict SSE event schemas for execution-snapshot catch-up and output tailing."""

from typing import Annotated

from pydantic import Field

from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_schema import (
    LaunchLedgerStatus,
)
from app.orchestration.schema.types.autonomy_types import SignedInt32, SnapshotUUID
from app.orchestration.schema.types.orchestration_types import UInt64
from app.shared.base_schema import StrictRootSchemaModel, StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID


class SnapshotOutputPrefixEvent(StrictSchemaModel):
    """Initial catch-up SSE data frame emitted under ``event: snapshot_prefix``."""

    snapshot_id: Annotated[
        SnapshotUUID,
        Field(alias="snapshotId", description="Execution snapshot identity."),
    ]
    workspace_id: Annotated[
        WireUUID,
        Field(alias="workspaceId", description="Owning Workspace identity."),
    ]
    offset: Annotated[
        UInt64,
        Field(description="Cumulative byte offset after this catch-up prefix."),
    ]
    text: Annotated[
        str,
        Field(description="Buffered UTF-8 output slice from fromOffset to offset."),
    ]
    status: Annotated[
        LaunchLedgerStatus,
        Field(description="Current launch-ledger status for this snapshot."),
    ]


class SnapshotOutputDeltaEvent(StrictSchemaModel):
    """Incremental live output SSE data frame emitted under ``event: delta``."""

    snapshot_id: Annotated[
        SnapshotUUID,
        Field(alias="snapshotId", description="Execution snapshot identity."),
    ]
    offset: Annotated[
        UInt64,
        Field(description="Cumulative byte offset after applying chunk."),
    ]
    chunk: Annotated[
        str,
        Field(description="Incremental UTF-8 output chunk."),
    ]


class SnapshotOutputCompletedEvent(StrictSchemaModel):
    """Terminal SSE data frame emitted under ``event: completed``."""

    snapshot_id: Annotated[
        SnapshotUUID,
        Field(alias="snapshotId", description="Execution snapshot identity."),
    ]
    total_bytes: Annotated[
        UInt64,
        Field(alias="totalBytes", description="Total output bytes observed for this snapshot."),
    ]
    status: Annotated[
        LaunchLedgerStatus,
        Field(description="Terminal or observed launch-ledger status when stream completed."),
    ]
    exit_code: Annotated[
        SignedInt32 | None,
        Field(alias="exitCode", description="Observed process exit code, or null."),
    ]


type SnapshotOutputStreamPayload = (
    SnapshotOutputPrefixEvent | SnapshotOutputDeltaEvent | SnapshotOutputCompletedEvent
)


class ExecutionSnapshotOutputStreamEvent(StrictRootSchemaModel[SnapshotOutputStreamPayload]):
    """Union contract registered in diagnostics for snapshot output-stream SSE payloads."""
