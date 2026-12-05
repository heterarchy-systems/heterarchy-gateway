"""Wire-safe type aliases for Console Model Catalog BFF schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireModelCatalogProvider = Annotated[
    CliEngineEnum,
    BeforeValidator(partial(parse_wire_enum, CliEngineEnum)),
]
