"""Wire enum type aliases for Console S5 system-health and Doctor schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireDoctorActionKind = Annotated[
    DoctorActionKindEnum,
    BeforeValidator(partial(parse_wire_enum, DoctorActionKindEnum)),
]
