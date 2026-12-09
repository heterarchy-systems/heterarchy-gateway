"""Native Organization Mission wire aliases with exact enum and contract bound parsing."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationCandidateEffectiveResponseEnum,
    OrganizationCandidateEvidenceKindEnum,
    OrganizationCandidateResponseEnum,
    OrganizationDispositionKindEnum,
    OrganizationMeritHoldReasonEnum,
    OrganizationMeritLeaderlessReasonEnum,
    OrganizationMeritOutcomeEnum,
    OrganizationMissionCloseReasonEnum,
    OrganizationMissionLimitEnum,
    OrganizationMissionPlanStateEnum,
    OrganizationMissionStateEnum,
    OrganizationObligationStatusEnum,
    OrganizationPerformanceStateEnum,
    OrganizationVerdictEnum,
)
from app.shared.types.wire_scalar_types import Int64, parse_wire_enum, require_non_blank_str


def require_utf8_byte_length(value: str, *, min_bytes: int, max_bytes: int, label: str) -> str:
    """Bound a string by its UTF-8 encoded length, as the contract counts bytes.

    Args:
        value: Input string to validate.
        min_bytes: Smallest accepted encoded length.
        max_bytes: Largest accepted encoded length.
        label: Field label included in validation errors.
    Return:
        Original string when its encoded length is within bounds.
    """
    encoded_length = len(value.encode("utf-8"))
    if not min_bytes <= encoded_length <= max_bytes:
        raise ValueError(f"{label} must be {min_bytes}..={max_bytes} UTF-8 bytes")
    result = value
    return result


type NonNegativeMissionRevision = Annotated[Int64, Field(ge=0)]
type PositiveMissionRevision = Annotated[Int64, Field(ge=1)]
type MissionWeightSum = Annotated[Int64, Field(ge=0)]
type MissionObligationWeight = Annotated[
    int,
    Field(
        ge=int(OrganizationMissionLimitEnum.MIN_OBLIGATION_WEIGHT),
        le=int(OrganizationMissionLimitEnum.MAX_STORED_OBLIGATION_WEIGHT),
    ),
]
type MissionObligationStars = Annotated[
    int,
    Field(
        ge=int(OrganizationMissionLimitEnum.MIN_OBLIGATION_WEIGHT),
        le=int(OrganizationMissionLimitEnum.MAX_OBLIGATION_STARS),
    ),
]
type MissionPurpose = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="Mission purpose")),
    AfterValidator(
        partial(
            require_utf8_byte_length,
            min_bytes=1,
            max_bytes=int(OrganizationMissionLimitEnum.MAX_PURPOSE_BYTES),
            label="Mission purpose",
        )
    ),
]
type MissionAcceptanceCriteria = Annotated[
    str,
    AfterValidator(
        partial(
            require_utf8_byte_length,
            min_bytes=1,
            max_bytes=int(OrganizationMissionLimitEnum.MAX_ACCEPTANCE_CRITERIA_BYTES),
            label="Obligation acceptanceCriteria",
        )
    ),
]
type MissionText = Annotated[
    str,
    Field(min_length=1, max_length=int(OrganizationMissionLimitEnum.MAX_TEXT_CHARS)),
]

type MissionCandidateIdList = Annotated[
    list[NonNilCanonicalOrganizationUUID],
    Field(max_length=int(OrganizationMissionLimitEnum.MAX_CANDIDATES)),
]

type MissionState = Annotated[
    OrganizationMissionStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMissionStateEnum)),
]
type MissionCloseReason = Annotated[
    OrganizationMissionCloseReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMissionCloseReasonEnum)),
]
type MissionPlanState = Annotated[
    OrganizationMissionPlanStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMissionPlanStateEnum)),
]
type ObligationStatus = Annotated[
    OrganizationObligationStatusEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationObligationStatusEnum)),
]
type MissionVerdict = Annotated[
    OrganizationVerdictEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationVerdictEnum)),
]
type CandidateResponse = Annotated[
    OrganizationCandidateResponseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCandidateResponseEnum)),
]
type CandidateEffectiveResponse = Annotated[
    OrganizationCandidateEffectiveResponseEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCandidateEffectiveResponseEnum)),
]
type CandidateEvidenceKind = Annotated[
    OrganizationCandidateEvidenceKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationCandidateEvidenceKindEnum)),
]
type PerformanceState = Annotated[
    OrganizationPerformanceStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationPerformanceStateEnum)),
]
type DispositionKind = Annotated[
    OrganizationDispositionKindEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationDispositionKindEnum)),
]
type MeritOutcome = Annotated[
    OrganizationMeritOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMeritOutcomeEnum)),
]
type MeritHoldReason = Annotated[
    OrganizationMeritHoldReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMeritHoldReasonEnum)),
]
type MeritLeaderlessReason = Annotated[
    OrganizationMeritLeaderlessReasonEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationMeritLeaderlessReasonEnum)),
]
