"""Wire enum type aliases for Orchestration realtime event streams."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.orchestration.realtime_enums import (
    RealtimeEventKindEnum,
    RealtimeResyncUnitReasonEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type RealtimeEventKind = Annotated[
    RealtimeEventKindEnum,
    BeforeValidator(partial(parse_wire_enum, RealtimeEventKindEnum)),
]
type RealtimeResyncUnitReason = Annotated[
    RealtimeResyncUnitReasonEnum,
    BeforeValidator(partial(parse_wire_enum, RealtimeResyncUnitReasonEnum)),
]
