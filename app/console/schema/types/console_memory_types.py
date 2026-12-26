"""Wire-safe type aliases for G5 DAG settlement memory admission schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_memory_enums import (
    AlexandriaNoteTypeEnum,
    MemoryAdmissionDispositionEnum,
    MemoryDeferredDecisionActionEnum,
    MemoryDeferredResolutionStatusEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireAlexandriaNoteType = Annotated[
    AlexandriaNoteTypeEnum,
    BeforeValidator(partial(parse_wire_enum, AlexandriaNoteTypeEnum)),
]

type WireMemoryAdmissionDisposition = Annotated[
    MemoryAdmissionDispositionEnum,
    BeforeValidator(partial(parse_wire_enum, MemoryAdmissionDispositionEnum)),
]

type WireMemoryDeferredResolutionStatus = Annotated[
    MemoryDeferredResolutionStatusEnum,
    BeforeValidator(partial(parse_wire_enum, MemoryDeferredResolutionStatusEnum)),
]

type WireMemoryDeferredDecisionAction = Annotated[
    MemoryDeferredDecisionActionEnum,
    BeforeValidator(partial(parse_wire_enum, MemoryDeferredDecisionActionEnum)),
]
