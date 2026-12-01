"""Closed request-validation and wire types for Mixed public routes."""

from functools import partial
from typing import Annotated, Literal

from pydantic import BeforeValidator
from typing_extensions import TypedDict

from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.mixed_enums import SkillScopeEnum
from app.shared.types.wire_scalar_types import parse_wire_enum

type ConsoleChatApprovalMode = Annotated[
    ConsoleChatApprovalModeEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleChatApprovalModeEnum)),
]

type SkillScope = Annotated[
    SkillScopeEnum,
    BeforeValidator(partial(parse_wire_enum, SkillScopeEnum)),
]


class MixedRequestValidationIssue(TypedDict, total=True, closed=True):
    """Pydantic-compatible issue for a path/body context mismatch."""

    type: Literal["value_error"]
    loc: tuple[str, ...]
    msg: str
    input: str
