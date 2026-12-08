"""Forge wire-type aliases preserving Rust bounds and strict JSON scalars."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.shared.ingredient_element.forge.forge_enums import (
    ActivityLivenessEnum,
    ActivityStateEnum,
    DagLineageKindEnum,
    DagNodeLifecycleEnum,
    DagNodeStatusEnum,
    DagRunWorkspaceModeEnum,
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    ForgePrincipalKindEnum,
    LocationStateEnum,
    SettlementJournalStateEnum,
    WriterLeaseRecoveryActionEnum,
    WriterLeaseScopeKindEnum,
    WriterLeaseStateEnum,
    WriterLeaseStatusEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.wire_scalar_types import (
    Int64 as WireInt64,
)
from app.shared.types.wire_scalar_types import (
    UInt32 as WireUInt32,
)
from app.shared.types.wire_scalar_types import (
    UInt64 as WireUInt64,
)
from app.shared.types.wire_scalar_types import (
    WireUUID,
    parse_wire_enum,
)

ForgeUUID = WireUUID
Int64 = WireInt64
UInt32 = WireUInt32
UInt64 = WireUInt64

type ForgeCommandOp = Annotated[
    ForgeCommandOpEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeCommandOpEnum)),
]
type ForgeErrorCode = Annotated[
    ForgeErrorCodeEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeErrorCodeEnum)),
]
type ForgePrincipalKind = Annotated[
    ForgePrincipalKindEnum,
    BeforeValidator(partial(parse_wire_enum, ForgePrincipalKindEnum)),
]
type LocationState = Annotated[
    LocationStateEnum,
    BeforeValidator(partial(parse_wire_enum, LocationStateEnum)),
]
type ActivityState = Annotated[
    ActivityStateEnum,
    BeforeValidator(partial(parse_wire_enum, ActivityStateEnum)),
]
type ActivityLiveness = Annotated[
    ActivityLivenessEnum,
    BeforeValidator(partial(parse_wire_enum, ActivityLivenessEnum)),
]
type DagNodeLifecycle = Annotated[
    DagNodeLifecycleEnum,
    BeforeValidator(partial(parse_wire_enum, DagNodeLifecycleEnum)),
]
type DagNodeStatus = Annotated[
    DagNodeStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DagNodeStatusEnum)),
]
type DagLineageKind = Annotated[
    DagLineageKindEnum,
    BeforeValidator(partial(parse_wire_enum, DagLineageKindEnum)),
]
type DagRunWorkspaceMode = Annotated[
    DagRunWorkspaceModeEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunWorkspaceModeEnum)),
]
type WriterLeaseScopeKind = Annotated[
    WriterLeaseScopeKindEnum,
    BeforeValidator(partial(parse_wire_enum, WriterLeaseScopeKindEnum)),
]
type WriterLeaseState = Annotated[
    WriterLeaseStateEnum,
    BeforeValidator(partial(parse_wire_enum, WriterLeaseStateEnum)),
]
type WriterLeaseStatus = Annotated[
    WriterLeaseStatusEnum,
    BeforeValidator(partial(parse_wire_enum, WriterLeaseStatusEnum)),
]
type WriterLeaseRecoveryAction = Annotated[
    WriterLeaseRecoveryActionEnum,
    BeforeValidator(partial(parse_wire_enum, WriterLeaseRecoveryActionEnum)),
]
type SettlementJournalState = Annotated[
    SettlementJournalStateEnum,
    BeforeValidator(partial(parse_wire_enum, SettlementJournalStateEnum)),
]

type WriterLeaseRevision = Annotated[Int64, Field(gt=0)]


def validate_found_boolean(value: JsonValue, *, resource: str) -> JsonValue:
    """Reject non-boolean values before a tagged `found` discriminator is matched.

    Args:
        value: Unvalidated JSON result input.
        resource: Human-readable resource label for error messages.
    Return:
        Unmodified input with a verified boolean discriminator.
    """
    if isinstance(value, dict) and "found" in value and type(value["found"]) is not bool:
        raise ValueError(f"{resource} found discriminator must be a boolean")
    result = value
    return result
