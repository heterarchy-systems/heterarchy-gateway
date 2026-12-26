"""Forge wire-type aliases preserving Rust bounds and strict JSON scalars."""

from functools import partial
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field

from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    ForgeLocationRemovalCleanupEnum,
    LocationStateEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.wire_scalar_types import (
    Int64 as WireInt64,
)
from app.shared.types.wire_scalar_types import (
    WireUUID,
    parse_wire_enum,
)

ForgeUUID = WireUUID
Int64 = WireInt64

type ForgeCommandOp = Annotated[
    ForgeCommandOpEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeCommandOpEnum)),
]
type ForgeErrorCode = Annotated[
    ForgeErrorCodeEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeErrorCodeEnum)),
]
type LocationState = Annotated[
    LocationStateEnum,
    BeforeValidator(partial(parse_wire_enum, LocationStateEnum)),
]
type ForgeLocationRemovalCleanup = Annotated[
    ForgeLocationRemovalCleanupEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeLocationRemovalCleanupEnum)),
]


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
