"""Wire type aliases for Console Hub schedule schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalDecisionEnum,
    ScheduleComposerApprovalModeEnum,
    ScheduleComposerRoleEnum,
    ScheduleCreatorKindEnum,
    ScheduleOccurrenceResolutionEnum,
    ScheduleSlotSelectionModeEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireScheduleComposerRole = Annotated[
    ScheduleComposerRoleEnum, BeforeValidator(partial(parse_wire_enum, ScheduleComposerRoleEnum))
]
type WireScheduleSlotSelectionMode = Annotated[
    ScheduleSlotSelectionModeEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleSlotSelectionModeEnum)),
]
type WireScheduleApprovalMode = Annotated[
    ScheduleComposerApprovalModeEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleComposerApprovalModeEnum)),
]
type WireScheduleCliProvider = Annotated[
    ConsoleCliProviderEnum, BeforeValidator(partial(parse_wire_enum, ConsoleCliProviderEnum))
]
type WireScheduleCreatorKind = Annotated[
    ScheduleCreatorKindEnum, BeforeValidator(partial(parse_wire_enum, ScheduleCreatorKindEnum))
]
type WireScheduleApprovalDecision = Annotated[
    ScheduleApprovalDecisionEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleApprovalDecisionEnum)),
]
type WireScheduleOccurrenceResolution = Annotated[
    ScheduleOccurrenceResolutionEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleOccurrenceResolutionEnum)),
]
