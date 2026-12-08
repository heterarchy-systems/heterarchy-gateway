"""Native Organization governance wire aliases with exact enum and contract bound parsing."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationGovernanceLimitEnum,
    OrganizationMotionEligibilityEnum,
    OrganizationMotionKindEnum,
    OrganizationMotionOutcomeEnum,
    OrganizationMotionPositionEnum,
    OrganizationMotionStateEnum,
    OrganizationMotionVoidReasonEnum,
)
from app.shared.types.wire_scalar_types import Int64, parse_wire_enum

type MotionRevision = Annotated[
    int,
    Field(
        ge=int(OrganizationGovernanceLimitEnum.OPEN_MOTION_REVISION),
        le=int(OrganizationGovernanceLimitEnum.CLOSED_MOTION_REVISION),
    ),
]
type MotionRegisteredMemberCount = Annotated[
    int,
    Field(
        ge=int(OrganizationGovernanceLimitEnum.MIN_REGISTERED_MEMBERS),
        le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
    ),
]
type MotionElectorateCount = Annotated[
    int,
    Field(
        ge=int(OrganizationGovernanceLimitEnum.MIN_ELECTORATE),
        le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
    ),
]
type MotionRequiredQuorum = Annotated[
    int,
    Field(
        ge=int(OrganizationGovernanceLimitEnum.MIN_REQUIRED_QUORUM),
        le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
    ),
]
type MotionMinimumYesVotes = Annotated[
    int,
    Field(
        ge=int(OrganizationGovernanceLimitEnum.MIN_YES_VOTES),
        le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE),
    ),
]
type MotionVoteCount = Annotated[
    int,
    Field(ge=0, le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE)),
]
type MotionBallotSequence = Annotated[
    int,
    Field(ge=1, le=int(OrganizationGovernanceLimitEnum.MAX_ELECTORATE)),
]
type MotionPerformanceWeight = Annotated[Int64, Field(ge=0)]

type MotionKind = Annotated[
    OrganizationMotionKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionKindEnum)),
]
type MotionState = Annotated[
    OrganizationMotionStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionStateEnum)),
]
type MotionOutcome = Annotated[
    OrganizationMotionOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionOutcomeEnum)),
]
type MotionVoidReason = Annotated[
    OrganizationMotionVoidReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionVoidReasonEnum)),
]
type MotionPosition = Annotated[
    OrganizationMotionPositionEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionPositionEnum)),
]
type MotionEligibility = Annotated[
    OrganizationMotionEligibilityEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMotionEligibilityEnum)),
]
type BallotChoice = Annotated[
    OrganizationBallotChoiceEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationBallotChoiceEnum)),
]
