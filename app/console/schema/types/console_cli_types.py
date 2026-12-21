"""Wire-safe enum validation aliases for Console CLI quota schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_cli_enums import (
    CliErrorCodeEnum,
    CliQuotaIssueEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    AntigravityQuotaGroupEnum,
    ClaudeQuotaBucketEnum,
    CliQuotaStateEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireAntigravityQuotaGroup = Annotated[
    AntigravityQuotaGroupEnum,
    BeforeValidator(partial(parse_wire_enum, AntigravityQuotaGroupEnum)),
]
type WireClaudeQuotaBucket = Annotated[
    ClaudeQuotaBucketEnum,
    BeforeValidator(partial(parse_wire_enum, ClaudeQuotaBucketEnum)),
]
type WireCliQuotaState = Annotated[
    CliQuotaStateEnum,
    BeforeValidator(partial(parse_wire_enum, CliQuotaStateEnum)),
]
type WireCliQuotaIssue = Annotated[
    CliQuotaIssueEnum,
    BeforeValidator(partial(parse_wire_enum, CliQuotaIssueEnum)),
]
type WireCliErrorCode = Annotated[
    CliErrorCodeEnum,
    BeforeValidator(partial(parse_wire_enum, CliErrorCodeEnum)),
]
