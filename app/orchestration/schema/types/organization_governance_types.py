"""Native Organization governance wire aliases with exact enum and contract bound parsing."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationGovernanceLimitEnum,
    OrganizationGovernanceTurnStateEnum,
    OrganizationGovernanceTurnSubjectKindEnum,
    OrganizationMotionEligibilityEnum,
    OrganizationMotionKindEnum,
    OrganizationMotionOutcomeEnum,
    OrganizationMotionPositionEnum,
    OrganizationMotionStateEnum,
    OrganizationMotionVoidReasonEnum,
    OrganizationOwnerDecisionKindEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationOwnerResolutionEnum,
    OrganizationSuccessorCriterionEnum,
    OrganizationSuccessorDisqualifiedReasonEnum,
    OrganizationSuccessorJudgmentEnum,
    OrganizationSuccessorMemberStandingEnum,
    OrganizationSuccessorNotSelectedReasonEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
    OrganizationSuccessorSelectionPhaseEnum,
    OrganizationSuccessorSelectionStateEnum,
    OrganizationSuccessorSelectionVoidReasonEnum,
    OrganizationSuccessorStandingEnum,
    OrganizationSuccessorStatementInvalidReasonEnum,
    OrganizationSuccessorStatementStateEnum,
    OrganizationSuccessorWaitingReasonEnum,
)
from app.shared.types.wire_scalar_types import Int64, parse_wire_enum, require_non_blank_str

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

type SelectionRound = Annotated[
    Int64,
    Field(ge=int(OrganizationGovernanceLimitEnum.MIN_SELECTION_ROUND)),
]
type GovernanceTurnAttempt = Annotated[
    int,
    Field(ge=1, le=int(OrganizationGovernanceLimitEnum.MAX_TURN_ATTEMPTS)),
]
type SuccessorWorkCount = Annotated[Int64, Field(ge=0)]
type SuccessorPolicyThreshold = Annotated[Int64, Field(ge=0)]
type SuccessorText = Annotated[
    str,
    Field(
        min_length=1,
        max_length=int(OrganizationGovernanceLimitEnum.MAX_SUCCESSOR_TEXT_CHARS),
    ),
    AfterValidator(partial(require_non_blank_str, label="Successor selection text")),
]
type GovernanceTurnLabel = Annotated[str, Field(min_length=1)]
type GovernanceTurnReleaseCount = Annotated[Int64, Field(ge=0)]

type SuccessorStanding = Annotated[
    OrganizationSuccessorStandingEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorStandingEnum)),
]
type SuccessorWaitingReason = Annotated[
    OrganizationSuccessorWaitingReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorWaitingReasonEnum)),
]
type SelectionState = Annotated[
    OrganizationSuccessorSelectionStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorSelectionStateEnum)),
]
type SelectionPhase = Annotated[
    OrganizationSuccessorSelectionPhaseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorSelectionPhaseEnum)),
]
type SelectionOutcome = Annotated[
    OrganizationSuccessorSelectionOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorSelectionOutcomeEnum)),
]
type SelectionNotSelectedReason = Annotated[
    OrganizationSuccessorNotSelectedReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorNotSelectedReasonEnum)),
]
type SelectionVoidReason = Annotated[
    OrganizationSuccessorSelectionVoidReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorSelectionVoidReasonEnum)),
]
type SuccessorDisqualifiedReason = Annotated[
    OrganizationSuccessorDisqualifiedReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorDisqualifiedReasonEnum)),
]
type SuccessorMemberStanding = Annotated[
    OrganizationSuccessorMemberStandingEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorMemberStandingEnum)),
]
type SuccessorStatementState = Annotated[
    OrganizationSuccessorStatementStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorStatementStateEnum)),
]
type SuccessorStatementInvalidReason = Annotated[
    OrganizationSuccessorStatementInvalidReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorStatementInvalidReasonEnum)),
]
type SuccessorCriterion = Annotated[
    OrganizationSuccessorCriterionEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorCriterionEnum)),
]
type SuccessorJudgment = Annotated[
    OrganizationSuccessorJudgmentEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationSuccessorJudgmentEnum)),
]
type GovernanceTurnSubjectKind = Annotated[
    OrganizationGovernanceTurnSubjectKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationGovernanceTurnSubjectKindEnum)),
]
type GovernanceTurnState = Annotated[
    OrganizationGovernanceTurnStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationGovernanceTurnStateEnum)),
]
type OwnerDecisionKind = Annotated[
    OrganizationOwnerDecisionKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOwnerDecisionKindEnum)),
]
type OwnerDecisionState = Annotated[
    OrganizationOwnerDecisionStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOwnerDecisionStateEnum)),
]
type OwnerResolution = Annotated[
    OrganizationOwnerResolutionEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOwnerResolutionEnum)),
]
