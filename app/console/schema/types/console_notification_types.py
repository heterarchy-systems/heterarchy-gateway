"""Wire enum type aliases for Console notification triage request schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationTriageActionEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireNotificationCategory = Annotated[
    ConsoleNotificationCategoryEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleNotificationCategoryEnum)),
]
type WireNotificationTriageAction = Annotated[
    ConsoleNotificationTriageActionEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleNotificationTriageActionEnum)),
]
