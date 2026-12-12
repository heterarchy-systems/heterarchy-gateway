"""Situation Board wire aliases with exact source enum and non-blank text parsing."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

from app.shared.ingredient_element.orchestration.situation_board_enums import (
    BackendSituationBoardItemKindEnum,
    BackendSituationBoardUpcomingKindEnum,
    GatewaySituationBoardItemKindEnum,
    GatewaySituationBoardUpcomingKindEnum,
    SituationBoardBucketEnum,
    SituationBoardDrillDownTargetEnum,
    SituationBoardWaitReasonEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum, require_non_blank_str

type NonBlankSituationBoardText = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(partial(require_non_blank_str, label="Situation board text")),
]

type SituationBoardBucket = Annotated[
    SituationBoardBucketEnum,
    BeforeValidator(partial(parse_wire_enum, SituationBoardBucketEnum)),
]
type BackendSituationBoardItemKind = Annotated[
    BackendSituationBoardItemKindEnum,
    BeforeValidator(partial(parse_wire_enum, BackendSituationBoardItemKindEnum)),
]
type GatewaySituationBoardItemKind = Annotated[
    GatewaySituationBoardItemKindEnum,
    BeforeValidator(partial(parse_wire_enum, GatewaySituationBoardItemKindEnum)),
]
type SituationBoardWaitReason = Annotated[
    SituationBoardWaitReasonEnum,
    BeforeValidator(partial(parse_wire_enum, SituationBoardWaitReasonEnum)),
]
type BackendSituationBoardUpcomingKind = Annotated[
    BackendSituationBoardUpcomingKindEnum,
    BeforeValidator(partial(parse_wire_enum, BackendSituationBoardUpcomingKindEnum)),
]
type GatewaySituationBoardUpcomingKind = Annotated[
    GatewaySituationBoardUpcomingKindEnum,
    BeforeValidator(partial(parse_wire_enum, GatewaySituationBoardUpcomingKindEnum)),
]
type SituationBoardDrillDownTarget = Annotated[
    SituationBoardDrillDownTargetEnum,
    BeforeValidator(partial(parse_wire_enum, SituationBoardDrillDownTargetEnum)),
]
