"""Forge wire-type aliases preserving Rust bounds and strict JSON scalars."""

from functools import partial
from typing import Annotated, Literal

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
    ForgeLocationRemovalCleanupEnum,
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
type ForgeLocationRemovalCleanup = Annotated[
    ForgeLocationRemovalCleanupEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeLocationRemovalCleanupEnum)),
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


def _require_true(value: JsonValue) -> Literal[True]:
    """Reject non-boolean values before the success literal discriminator."""
    if type(value) is not bool or value is not True:
        raise ValueError("Forge success discriminator must be boolean true")
    result: Literal[True] = True
    return result


def _require_false(value: JsonValue) -> Literal[False]:
    """Reject non-boolean values before the failure literal discriminator."""
    if type(value) is not bool or value is not False:
        raise ValueError("Forge failure discriminator must be boolean false")
    result: Literal[False] = False
    return result


type ForgeApiVersion = Annotated[int, Field(strict=True, ge=1, le=1)]
type ForgeSuccessFlag = Annotated[Literal[True], BeforeValidator(_require_true)]
type ForgeFailureFlag = Annotated[Literal[False], BeforeValidator(_require_false)]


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
