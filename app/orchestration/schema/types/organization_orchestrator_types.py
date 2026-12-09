"""Organization-level governance wire aliases with exact enum parsing."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorCandidacyEnum,
    OrganizationOrchestratorCandidateBlockEnum,
    OrganizationOrchestratorDecidedKindEnum,
    OrganizationOrchestratorDecidedOutcomeEnum,
    OrganizationOrchestratorDecisionCauseEnum,
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorDisqualifiedReasonEnum,
    OrganizationOrchestratorFixedRoleEnum,
    OrganizationOrchestratorLeaderStandingEnum,
    OrganizationOrchestratorMemberEligibilityEnum,
    OrganizationOrchestratorMemberResultEnum,
    OrganizationOrchestratorMistakeFactEnum,
    OrganizationOrchestratorMotionOutcomeEnum,
    OrganizationOrchestratorNotSelectedReasonEnum,
    OrganizationOrchestratorOpenedKindEnum,
    OrganizationOrchestratorRecallOpenedKindEnum,
    OrganizationOrchestratorReplacementCauseEnum,
    OrganizationOrchestratorReplacementCloserEnum,
    OrganizationOrchestratorReplacementStateEnum,
    OrganizationOrchestratorResolutionEnum,
    OrganizationOrchestratorRetentionSourceEnum,
    OrganizationOrchestratorSeatBasisEnum,
    OrganizationOrchestratorSeatStandingEnum,
    OrganizationOrchestratorSignalCloseReasonEnum,
    OrganizationOrchestratorSignalKindEnum,
    OrganizationOrchestratorVerifierPoolEnum,
    OrganizationOrchestratorVoidReasonEnum,
)
from app.shared.types.wire_scalar_types import Int64, parse_wire_enum

type OrchestratorRank = Annotated[Int64, Field(ge=1)]

type OrchestratorSignalKind = Annotated[
    OrganizationOrchestratorSignalKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorSignalKindEnum)),
]
type OrchestratorSignalCloseReason = Annotated[
    OrganizationOrchestratorSignalCloseReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorSignalCloseReasonEnum)),
]
type OrchestratorMistakeFact = Annotated[
    OrganizationOrchestratorMistakeFactEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorMistakeFactEnum)),
]
type OrchestratorLeaderStanding = Annotated[
    OrganizationOrchestratorLeaderStandingEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorLeaderStandingEnum)),
]
type OrchestratorSeatStanding = Annotated[
    OrganizationOrchestratorSeatStandingEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorSeatStandingEnum)),
]
type OrchestratorRetentionSource = Annotated[
    OrganizationOrchestratorRetentionSourceEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorRetentionSourceEnum)),
]
type OrchestratorCandidateBlock = Annotated[
    OrganizationOrchestratorCandidateBlockEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorCandidateBlockEnum)),
]
type OrchestratorDisqualifiedReason = Annotated[
    OrganizationOrchestratorDisqualifiedReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorDisqualifiedReasonEnum)),
]
type OrchestratorReplacementState = Annotated[
    OrganizationOrchestratorReplacementStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorReplacementStateEnum)),
]
type OrchestratorReplacementCause = Annotated[
    OrganizationOrchestratorReplacementCauseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorReplacementCauseEnum)),
]
type OrchestratorReplacementCloser = Annotated[
    OrganizationOrchestratorReplacementCloserEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorReplacementCloserEnum)),
]
type OrchestratorMotionOutcome = Annotated[
    OrganizationOrchestratorMotionOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorMotionOutcomeEnum)),
]
type OrchestratorVoidReason = Annotated[
    OrganizationOrchestratorVoidReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorVoidReasonEnum)),
]
type OrchestratorNotSelectedReason = Annotated[
    OrganizationOrchestratorNotSelectedReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorNotSelectedReasonEnum)),
]
type OrchestratorMemberEligibility = Annotated[
    OrganizationOrchestratorMemberEligibilityEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorMemberEligibilityEnum)),
]
type OrchestratorFixedRole = Annotated[
    OrganizationOrchestratorFixedRoleEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorFixedRoleEnum)),
]
type OrchestratorCandidacy = Annotated[
    OrganizationOrchestratorCandidacyEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorCandidacyEnum)),
]
type OrchestratorVerifierPool = Annotated[
    OrganizationOrchestratorVerifierPoolEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorVerifierPoolEnum)),
]
type OrchestratorMemberResult = Annotated[
    OrganizationOrchestratorMemberResultEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorMemberResultEnum)),
]
type OrchestratorDecisionKind = Annotated[
    OrganizationOrchestratorDecisionKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorDecisionKindEnum)),
]
type OrchestratorDecisionCause = Annotated[
    OrganizationOrchestratorDecisionCauseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorDecisionCauseEnum)),
]
type OrchestratorResolution = Annotated[
    OrganizationOrchestratorResolutionEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorResolutionEnum)),
]
type OrchestratorSeatBasis = Annotated[
    OrganizationOrchestratorSeatBasisEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorSeatBasisEnum)),
]
type OrchestratorOpenedKind = Annotated[
    OrganizationOrchestratorOpenedKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorOpenedKindEnum)),
]
type OrchestratorRecallOpenedKind = Annotated[
    OrganizationOrchestratorRecallOpenedKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorRecallOpenedKindEnum)),
]
type OrchestratorDecidedKind = Annotated[
    OrganizationOrchestratorDecidedKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorDecidedKindEnum)),
]
type OrchestratorDecidedOutcome = Annotated[
    OrganizationOrchestratorDecidedOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationOrchestratorDecidedOutcomeEnum)),
]
