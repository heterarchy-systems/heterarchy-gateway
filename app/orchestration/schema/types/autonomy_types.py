"""Bounded primitive aliases used by Autonomy wire schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    LaunchUnknownReasonEnum,
)
from app.shared.types.wire_scalar_types import (
    INT32_MAX,
    INT32_MIN,
    Int64,
    NonNilWireUUID,
    UInt32,
    UInt64,
    parse_wire_enum,
)

type SnapshotUUID = NonNilWireUUID
type DagRevision = Annotated[Int64, Field(ge=1)]
type NonNegativeDagRevision = Annotated[Int64, Field(ge=0)]
type PositiveInt64 = Annotated[Int64, Field(gt=0)]
type SignedInt32 = Annotated[int, Field(ge=INT32_MIN, le=INT32_MAX)]
type WorkAttempt = UInt32
type UnsignedRevision = UInt64
type UnixTimestampMs = TimestampMs
type LaunchUnknownReason = Annotated[
    LaunchUnknownReasonEnum,
    BeforeValidator(partial(parse_wire_enum, LaunchUnknownReasonEnum)),
]
type Sha256DigestHex = Annotated[
    str,
    Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
