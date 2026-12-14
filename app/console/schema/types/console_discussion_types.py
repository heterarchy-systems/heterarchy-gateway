"""Wire-safe enum validation aliases for Console Discussion Arena schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatActionKindEnum,
    ConsoleDiscussionRoleEnum,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    AutopilotCoverageAxisEnum,
    AutopilotCoverageStatusEnum,
    DiscussionAssistantRunStatusEnum,
    DiscussionCitationKindEnum,
    DiscussionCompactionSourceEnum,
    DiscussionConsensusOutcomeEnum,
    DiscussionContextPresetEnum,
    DiscussionEvidenceRelationEnum,
    DiscussionEvidenceStatusEnum,
    DiscussionInterventionDispositionEnum,
    DiscussionInterventionKindEnum,
    DiscussionInterventionLifecycleEnum,
    DiscussionIssueCategoryEnum,
    DiscussionIssueConsensusGradeEnum,
    DiscussionIssueStatusEnum,
    DiscussionMechanicalEvidenceStatusEnum,
    DiscussionPackSeatKeyEnum,
    DiscussionPauseResolutionActionEnum,
    DiscussionPersonaRoleScopeEnum,
    DiscussionPhaseKindEnum,
    DiscussionPremiseOverrideModeEnum,
    DiscussionQuestionStatusEnum,
    DiscussionRecommendedModeEnum,
    DiscussionRound1ModeEnum,
    DiscussionScheduleActionKindEnum,
    DiscussionScheduleTriggerKindEnum,
    DiscussionSeatProviderEnum,
    DiscussionSeatRoleEnum,
    DiscussionStanceKindEnum,
    DiscussionStatusEnum,
    DiscussionStepStatusEnum,
    DiscussionTerminationReasonEnum,
    DiscussionTurnRoleEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireDiscussionRole = Annotated[
    ConsoleDiscussionRoleEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleDiscussionRoleEnum)),
]

type WireDiscussionTurnRole = Annotated[
    DiscussionTurnRoleEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionTurnRoleEnum)),
]

type WireDiscussionSeatProvider = Annotated[
    DiscussionSeatProviderEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionSeatProviderEnum)),
]

type WireDiscussionStatus = Annotated[
    DiscussionStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionStatusEnum)),
]

type WireDiscussionStepStatus = Annotated[
    DiscussionStepStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionStepStatusEnum)),
]

type WireDiscussionActionKind = Annotated[
    ConsoleChatActionKindEnum,
    BeforeValidator(partial(parse_wire_enum, ConsoleChatActionKindEnum)),
]

type WireDiscussionPersonaRoleScope = Annotated[
    DiscussionPersonaRoleScopeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionPersonaRoleScopeEnum)),
]

type WireDiscussionPackSeatKey = Annotated[
    DiscussionPackSeatKeyEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionPackSeatKeyEnum)),
]

type WireDiscussionRecommendedMode = Annotated[
    DiscussionRecommendedModeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionRecommendedModeEnum)),
]

type WireDiscussionCitationKind = Annotated[
    DiscussionCitationKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionCitationKindEnum)),
]

type WireDiscussionCompactionSource = Annotated[
    DiscussionCompactionSourceEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionCompactionSourceEnum)),
]

type WireDiscussionTerminationReason = Annotated[
    DiscussionTerminationReasonEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionTerminationReasonEnum)),
]

type WireDiscussionConsensusOutcome = Annotated[
    DiscussionConsensusOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionConsensusOutcomeEnum)),
]

type WireDiscussionInterventionDisposition = Annotated[
    DiscussionInterventionDispositionEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionInterventionDispositionEnum)),
]

type WireDiscussionSeatRole = Annotated[
    DiscussionSeatRoleEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionSeatRoleEnum)),
]

type WireDiscussionPhaseKind = Annotated[
    DiscussionPhaseKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionPhaseKindEnum)),
]

type WireDiscussionIssueCategory = Annotated[
    DiscussionIssueCategoryEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionIssueCategoryEnum)),
]

type WireDiscussionIssueStatus = Annotated[
    DiscussionIssueStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionIssueStatusEnum)),
]

type WireDiscussionStanceKind = Annotated[
    DiscussionStanceKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionStanceKindEnum)),
]

type WireDiscussionEvidenceStatus = Annotated[
    DiscussionEvidenceStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionEvidenceStatusEnum)),
]

type WireDiscussionIssueConsensusGrade = Annotated[
    DiscussionIssueConsensusGradeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionIssueConsensusGradeEnum)),
]

type WireDiscussionInterventionKind = Annotated[
    DiscussionInterventionKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionInterventionKindEnum)),
]

type WireDiscussionInterventionLifecycle = Annotated[
    DiscussionInterventionLifecycleEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionInterventionLifecycleEnum)),
]

type WireDiscussionPremiseOverrideMode = Annotated[
    DiscussionPremiseOverrideModeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionPremiseOverrideModeEnum)),
]

type WireDiscussionPauseResolutionAction = Annotated[
    DiscussionPauseResolutionActionEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionPauseResolutionActionEnum)),
]

type WireDiscussionAssistantRunStatus = Annotated[
    DiscussionAssistantRunStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionAssistantRunStatusEnum)),
]

type WireDiscussionQuestionStatus = Annotated[
    DiscussionQuestionStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionQuestionStatusEnum)),
]

type WireDiscussionMechanicalEvidenceStatus = Annotated[
    DiscussionMechanicalEvidenceStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionMechanicalEvidenceStatusEnum)),
]

type WireDiscussionEvidenceRelation = Annotated[
    DiscussionEvidenceRelationEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionEvidenceRelationEnum)),
]

type WireDiscussionContextPreset = Annotated[
    DiscussionContextPresetEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionContextPresetEnum)),
]

type WireDiscussionRound1Mode = Annotated[
    DiscussionRound1ModeEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionRound1ModeEnum)),
]

type WireDiscussionScheduleActionKind = Annotated[
    DiscussionScheduleActionKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionScheduleActionKindEnum)),
]

type WireDiscussionScheduleTriggerKind = Annotated[
    DiscussionScheduleTriggerKindEnum,
    BeforeValidator(partial(parse_wire_enum, DiscussionScheduleTriggerKindEnum)),
]

type WireAutopilotCoverageAxis = Annotated[
    AutopilotCoverageAxisEnum,
    BeforeValidator(partial(parse_wire_enum, AutopilotCoverageAxisEnum)),
]

type WireAutopilotCoverageStatus = Annotated[
    AutopilotCoverageStatusEnum,
    BeforeValidator(partial(parse_wire_enum, AutopilotCoverageStatusEnum)),
]
