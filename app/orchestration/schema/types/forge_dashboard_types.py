"""Wire enum type aliases for the Forge CEO dashboard schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.orchestration.forge_dashboard_enums import (
    CanonicalDagStatusEnum,
    DashboardDagNodeStatusEnum,
    DashboardDagSourceStateEnum,
    ForgeGoalStatusKindEnum,
    ForgeGoalVerificationKindEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type ForgeGoalStatusKind = Annotated[
    ForgeGoalStatusKindEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeGoalStatusKindEnum)),
]
type ForgeGoalVerificationKind = Annotated[
    ForgeGoalVerificationKindEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeGoalVerificationKindEnum)),
]
type DashboardDagNodeStatus = Annotated[
    DashboardDagNodeStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DashboardDagNodeStatusEnum)),
]
type CanonicalDagStatus = Annotated[
    CanonicalDagStatusEnum,
    BeforeValidator(partial(parse_wire_enum, CanonicalDagStatusEnum)),
]
type DashboardDagSourceState = Annotated[
    DashboardDagSourceStateEnum,
    BeforeValidator(partial(parse_wire_enum, DashboardDagSourceStateEnum)),
]
