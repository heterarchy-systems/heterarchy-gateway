"""Wire type aliases for 2-tier Organization Collaboration contracts."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

from app.orchestration.schema.types.orchestration_types import Int64
from app.shared.ingredient_element.orchestration.organization_collab_enums import (
    OrganizationCollabDelegationTriggerEnum,
    OrganizationCollabLimitEnum,
    OrganizationCollabPacketKindEnum,
    OrganizationCollabSelectionModeEnum,
    OrganizationCollabStateEnum,
    OrganizationCollabTeamRunStateEnum,
    OrganizationCollabUnitKindEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum, require_non_blank_str

type NonNegativeCollabCount = Annotated[Int64, Field(ge=0)]
type PositiveCollabCount = Annotated[Int64, Field(ge=1)]
type CollabMaxRejectionRounds = Annotated[
    int,
    Field(
        ge=int(OrganizationCollabLimitEnum.MIN_PEER_REJECTION_ROUNDS),
        le=int(OrganizationCollabLimitEnum.MAX_PEER_REJECTION_ROUNDS),
    ),
]
type NonBlankCollabText = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(partial(require_non_blank_str, label="Organization collaboration field")),
]

type OrganizationCollabState = Annotated[
    OrganizationCollabStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabStateEnum)),
]
type OrganizationCollabSelectionMode = Annotated[
    OrganizationCollabSelectionModeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabSelectionModeEnum)),
]
type OrganizationCollabTeamRunState = Annotated[
    OrganizationCollabTeamRunStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabTeamRunStateEnum)),
]
type OrganizationCollabPacketKind = Annotated[
    OrganizationCollabPacketKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabPacketKindEnum)),
]
type OrganizationCollabUnitKind = Annotated[
    OrganizationCollabUnitKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabUnitKindEnum)),
]
type OrganizationCollabDelegationTrigger = Annotated[
    OrganizationCollabDelegationTriggerEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCollabDelegationTriggerEnum)),
]
