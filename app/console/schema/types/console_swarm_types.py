"""Type aliases for Console Swarm launch BFF schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleComposerRoleEnum
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireConsoleSwarmSlotRole = Annotated[
    ScheduleComposerRoleEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleComposerRoleEnum)),
]
