"""Native Organization governance wire aliases with exact enum and contract bound parsing."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationGovernanceDecidedKindEnum,
    OrganizationGovernanceDecidedOutcomeEnum,
    OrganizationGovernanceLimitEnum,
    OrganizationGovernanceOpenedKindEnum,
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
    OrganizationRecallActKindEnum,
    OrganizationRecallExclusionReasonEnum,
    OrganizationRecallInvalidCodeEnum,
    OrganizationRecallOriginEnum,
    OrganizationRecallPhaseEnum,
    OrganizationRecallReviewCauseEnum,
    OrganizationRecallSignalCloseReasonEnum,
    OrganizationRecallSignalKindEnum,
    OrganizationRecallSignalStateEnum,
    OrganizationRecallVoidCauseEnum,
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


def require_trimmed_char_length(value: str, *, max_chars: int, label: str) -> str:
    """Bound a string by its character count after trimming, as the contract counts it.

    Args:
        value: Input string to validate; it is forwarded unchanged.
        max_chars: Largest accepted trimmed character count.
        label: Field label included in validation errors.
    Return:
        Original string when its trimmed form has 1..=max_chars characters.
    """
    if not 1 <= len(value.strip()) <= max_chars:
        raise ValueError(f"{label} must be 1..={max_chars} characters after trimming")
    result = value
    return result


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
type GovernanceTurnAttempt = Annotated[Int64, Field(ge=1)]
type SuccessorWorkCount = Annotated[Int64, Field(ge=0)]
type SuccessorPolicyThreshold = Annotated[Int64, Field(ge=0)]
type SuccessorText = Annotated[
    str,
    Field(min_length=1),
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

type RecallOwnerGrounds = Annotated[
    str,
    AfterValidator(
        partial(
            require_trimmed_char_length,
            max_chars=int(OrganizationGovernanceLimitEnum.MAX_OWNER_GROUNDS_CHARS),
            label="Recall grounds",
        )
    ),
]
type RecallText = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(partial(require_non_blank_str, label="Recall text")),
]
type RecallFactCount = Annotated[Int64, Field(ge=0)]
type RecallOrigin = Annotated[
    OrganizationRecallOriginEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallOriginEnum)),
]
type RecallPhase = Annotated[
    OrganizationRecallPhaseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallPhaseEnum)),
]
type RecallVoidCause = Annotated[
    OrganizationRecallVoidCauseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallVoidCauseEnum)),
]
type RecallActKind = Annotated[
    OrganizationRecallActKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallActKindEnum)),
]
type RecallInvalidCode = Annotated[
    OrganizationRecallInvalidCodeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallInvalidCodeEnum)),
]
type RecallExclusionReason = Annotated[
    OrganizationRecallExclusionReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallExclusionReasonEnum)),
]
type RecallSignalKind = Annotated[
    OrganizationRecallSignalKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallSignalKindEnum)),
]
type RecallSignalState = Annotated[
    OrganizationRecallSignalStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallSignalStateEnum)),
]
type RecallSignalCloseReason = Annotated[
    OrganizationRecallSignalCloseReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallSignalCloseReasonEnum)),
]
type RecallReviewCause = Annotated[
    OrganizationRecallReviewCauseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationRecallReviewCauseEnum)),
]
type GovernanceOpenedKind = Annotated[
    OrganizationGovernanceOpenedKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationGovernanceOpenedKindEnum)),
]
type GovernanceDecidedKind = Annotated[
    OrganizationGovernanceDecidedKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationGovernanceDecidedKindEnum)),
]
type GovernanceDecidedOutcome = Annotated[
    OrganizationGovernanceDecidedOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationGovernanceDecidedOutcomeEnum)),
]
