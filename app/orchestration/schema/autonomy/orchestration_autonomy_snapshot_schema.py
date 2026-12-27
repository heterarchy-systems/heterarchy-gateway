"""Strict schemas for immutable execution snapshot operations."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.orchestration.schema.types.autonomy_types import (
    DagRevision,
    LaunchUnknownReason,
    SignedInt32,
    SnapshotUUID,
    UnixTimestampMs,
    UnsignedRevision,
    WorkAttempt,
)
from app.orchestration.schema.types.orchestration_types import (
    UInt32,
    UInt64,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    ExecutionSnapshotQueryFieldEnum,
    LaunchLedgerStatusEnum,
)
from app.shared.types.wire_scalar_types import WireUUID, parse_wire_enum

type LaunchLedgerStatus = Annotated[
    LaunchLedgerStatusEnum,
    BeforeValidator(partial(parse_wire_enum, LaunchLedgerStatusEnum)),
]


class SnapshotOutputChunkSchema(StrictSchemaModel):
    """One bounded, source-owned UTF-8 output range."""

    snapshot_id: Annotated[
        SnapshotUUID, Field(alias="snapshotId", description="Exact execution snapshot identity.")
    ]
    start_offset: Annotated[
        UInt64, Field(alias="startOffset", description="First UTF-8 byte offset in this range.")
    ]
    offset: Annotated[UInt64, Field(description="Exclusive UTF-8 byte end offset.")]
    text: Annotated[str, Field(description="Captured output in the selected byte range.")]
    closed: Annotated[bool, Field(description="Source has drained all output at this offset.")]
    truncated: Annotated[bool, Field(description="Whether the full stdout is unavailable.")]
    diagnostic_text: Annotated[
        str, Field(alias="diagnosticText", description="Bounded source stderr sample.")
    ]
    diagnostic_truncated: Annotated[
        bool,
        Field(
            alias="diagnosticTruncated", description="Whether the stderr sample reached its cap."
        ),
    ]


class ProcessOwnershipSchema(StrictSchemaModel):
    """Optional operating-system process-group witness."""

    pid: Annotated[UInt32, Field(description="Operating-system process identity.")]
    pgid: Annotated[UInt32, Field(description="Operating-system process-group identity.")]
    start_time: Annotated[
        str,
        Field(description="Process start-time witness.", alias="startTime"),
    ]
    boot_id: Annotated[str, Field(description="Operating-system boot identity.", alias="bootId")]


class LaunchLedgerStateSchema(StrictSchemaModel):
    """Recorded launch state and nullable process observations."""

    status: Annotated[
        LaunchLedgerStatus,
        Field(description="Recorded execution launch status."),
    ]
    ownership: Annotated[
        ProcessOwnershipSchema | None,
        Field(description="Process ownership witness, or null."),
    ]
    exit_code: Annotated[
        SignedInt32 | None,
        Field(description="Observed process exit code, or null.", alias="exitCode"),
    ]
    unknown_reason: Annotated[
        LaunchUnknownReason | None,
        Field(description="Reason for unknown execution state, or null.", alias="unknownReason"),
    ]
    observed_at_ms: Annotated[
        UnixTimestampMs | None,
        Field(
            description="State observation time in Unix milliseconds, or null.",
            alias="observedAtMs",
        ),
    ]


class LaunchLedgerRecordSchema(StrictSchemaModel):
    """Durable execution snapshot launch-ledger record."""

    snapshot_id: Annotated[
        SnapshotUUID,
        Field(description="Execution snapshot identity.", alias="snapshotId"),
    ]
    workspace_id: Annotated[
        WireUUID,
        Field(
            description="Workspace identity.",
            alias=ExecutionSnapshotQueryFieldEnum.WORKSPACE_ID.value,
        ),
    ]
    goal_id: Annotated[
        WireUUID,
        Field(description="Goal identity.", alias=ExecutionSnapshotQueryFieldEnum.GOAL_ID.value),
    ]
    dag_revision: Annotated[
        DagRevision,
        Field(
            description="Positive DAG revision.",
            alias=ExecutionSnapshotQueryFieldEnum.DAG_REVISION.value,
        ),
    ]
    node_id: Annotated[
        WireUUID,
        Field(
            description="DAG node identity.", alias=ExecutionSnapshotQueryFieldEnum.NODE_ID.value
        ),
    ]
    assignment_id: Annotated[
        WireUUID,
        Field(
            description="Agent assignment identity.",
            alias=ExecutionSnapshotQueryFieldEnum.ASSIGNMENT_ID.value,
        ),
    ]
    attempt: Annotated[
        WorkAttempt,
        Field(
            alias=ExecutionSnapshotQueryFieldEnum.ATTEMPT.value,
            description="Zero-based execution attempt.",
        ),
    ]
    state: Annotated[LaunchLedgerStateSchema, Field(description="Recorded launch state.")]
    revision: Annotated[
        UnsignedRevision,
        Field(gt=0, description="Positive launch-ledger revision."),
    ]
    updated_at_ms: Annotated[
        UnixTimestampMs,
        Field(description="Last record update time in Unix milliseconds.", alias="updatedAtMs"),
    ]


class ExecutionSnapshotQueryResponse(StrictSchemaModel):
    """Read one exact execution attempt and optional launch-ledger record."""

    workspace_id: Annotated[
        WireUUID,
        Field(
            description="Workspace identity selected by the URL path.",
            alias=ExecutionSnapshotQueryFieldEnum.WORKSPACE_ID.value,
        ),
    ]
    goal_id: Annotated[
        WireUUID,
        Field(description="Goal identity.", alias=ExecutionSnapshotQueryFieldEnum.GOAL_ID.value),
    ]
    dag_revision: Annotated[
        DagRevision,
        Field(
            description="Positive DAG revision.",
            alias=ExecutionSnapshotQueryFieldEnum.DAG_REVISION.value,
        ),
    ]
    node_id: Annotated[
        WireUUID,
        Field(
            description="DAG node identity.", alias=ExecutionSnapshotQueryFieldEnum.NODE_ID.value
        ),
    ]
    assignment_id: Annotated[
        WireUUID,
        Field(
            description="Agent assignment identity.",
            alias=ExecutionSnapshotQueryFieldEnum.ASSIGNMENT_ID.value,
        ),
    ]
    attempt: Annotated[
        WorkAttempt,
        Field(
            alias=ExecutionSnapshotQueryFieldEnum.ATTEMPT.value,
            description="Zero-based execution attempt.",
        ),
    ]
    record: Annotated[
        LaunchLedgerRecordSchema | None,
        Field(description="Matching launch-ledger record, or null when absent."),
    ]
