"""Wire-safe type aliases for Console project scope provisioning intent schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionIntentStatusEnum,
    ScopeProvisionStageEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireScopeProvisionIntentStatus = Annotated[
    ScopeProvisionIntentStatusEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeProvisionIntentStatusEnum)),
]
type WireScopeProvisionStage = Annotated[
    ScopeProvisionStageEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeProvisionStageEnum)),
]
type WireScopeIntentUncertainReason = Annotated[
    ScopeIntentUncertainReasonEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeIntentUncertainReasonEnum)),
]
