"""Type aliases for Console DAG-run launch BFF schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleComposerRoleEnum
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunContextPackDegradedSourceEnum,
    DagRunContextPackDeliveryStatusEnum,
    DagRunContextPackStatusEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireConsoleDagRunSlotRole = Annotated[
    ScheduleComposerRoleEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleComposerRoleEnum)),
]
type DagRunContextPackStatus = Annotated[
    DagRunContextPackStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunContextPackStatusEnum)),
]
type DagRunContextPackDegradedSource = Annotated[
    DagRunContextPackDegradedSourceEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunContextPackDegradedSourceEnum)),
]
type DagRunContextPackDeliveryStatus = Annotated[
    DagRunContextPackDeliveryStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunContextPackDeliveryStatusEnum)),
]
