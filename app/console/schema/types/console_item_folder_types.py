"""Wire type aliases for Console record folder schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleFolderItemKindEnum
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireFolderItemKind = Annotated[
    ConsoleFolderItemKindEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleFolderItemKindEnum)),
]
