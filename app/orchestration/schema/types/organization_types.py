"""Organization wire aliases with exact source enum and canonical UUID parsing."""

from functools import partial
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field, JsonValue

from app.shared.ingredient_element.orchestration.organization_enums import (
    ElectionStateEnum,
    LeadershipReviewPhaseEnum,
    LeadershipStateEnum,
    OrganizationLimitEnum,
    OrganizationStateEnum,
    OrganizationTeamLeadershipBasisEnum,
    OrganizationTeamLeadershipStateEnum,
    TeamMembershipStateEnum,
    TeamStateEnum,
    WorkCreditSubjectKindEnum,
)
from app.shared.types.wire_scalar_types import (
    Int64,
    UInt64,
    parse_wire_enum,
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)


def parse_canonical_organization_uuid(value: UUID | JsonValue) -> UUID:
    """Parse a UUID while requiring canonical lowercase hyphenated text.

    Args:
        value: UUID object or JSON UUID string supplied by caller or source.
    Return:
        Parsed canonical UUID.
    """
    parsed = parse_wire_uuid(value=value)
    if isinstance(value, str) and str(parsed) != value:
        raise ValueError("Organization identity must use canonical lowercase UUID text")
    result = parsed
    return result


type CanonicalOrganizationUUID = Annotated[
    UUID,
    BeforeValidator(parse_canonical_organization_uuid),
]
type NonNilCanonicalOrganizationUUID = Annotated[
    CanonicalOrganizationUUID,
    AfterValidator(require_non_nil_uuid),
]

type PositiveTeamRevision = Annotated[Int64, Field(ge=1)]
type UnsignedTeamRevision = UInt64
type NonNegativeLeadershipRevision = Annotated[Int64, Field(ge=0)]
type PositiveLeadershipRevision = Annotated[Int64, Field(ge=1)]
type NonNegativeInt64 = Annotated[Int64, Field(ge=0)]

type TeamState = Annotated[
    TeamStateEnum,
    BeforeValidator(partial(parse_wire_enum, TeamStateEnum)),
]
type TeamMembershipState = Annotated[
    TeamMembershipStateEnum,
    BeforeValidator(partial(parse_wire_enum, TeamMembershipStateEnum)),
]
type LeadershipState = Annotated[
    LeadershipStateEnum,
    BeforeValidator(partial(parse_wire_enum, LeadershipStateEnum)),
]
type ElectionState = Annotated[
    ElectionStateEnum,
    BeforeValidator(partial(parse_wire_enum, ElectionStateEnum)),
]
type LeadershipReviewPhase = Annotated[
    LeadershipReviewPhaseEnum,
    BeforeValidator(partial(parse_wire_enum, LeadershipReviewPhaseEnum)),
]
type WorkCreditSubjectKind = Annotated[
    WorkCreditSubjectKindEnum,
    BeforeValidator(partial(parse_wire_enum, WorkCreditSubjectKindEnum)),
]
type OrganizationState = Annotated[
    OrganizationStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationStateEnum)),
]
type OrganizationTeamLeadershipState = Annotated[
    OrganizationTeamLeadershipStateEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationTeamLeadershipStateEnum)),
]
type OrganizationTeamLeadershipBasis = Annotated[
    OrganizationTeamLeadershipBasisEnum,
    BeforeValidator(partial(parse_wire_enum, OrganizationTeamLeadershipBasisEnum)),
]
type PositiveOrganizationRevision = Annotated[Int64, Field(ge=1)]
type NonNegativeOrganizationCount = Annotated[Int64, Field(ge=0)]
type OrganizationTeamMaxMembers = Annotated[
    int,
    Field(
        ge=int(OrganizationLimitEnum.MIN_TEAM_MEMBERS),
        le=int(OrganizationLimitEnum.MAX_TEAM_MEMBERS),
    ),
]
type OrganizationDisplayName = Annotated[
    str,
    Field(min_length=1, max_length=int(OrganizationLimitEnum.MAX_DISPLAY_NAME_CHARS)),
    AfterValidator(
        partial(reject_control_chars, allow_newlines=False, label="Organization displayName")
    ),
]
type OrganizationPurpose = Annotated[
    str,
    Field(max_length=int(OrganizationLimitEnum.MAX_PURPOSE_CHARS)),
]
type OrganizationTeamName = Annotated[
    str,
    Field(min_length=1, max_length=int(OrganizationLimitEnum.MAX_TEAM_NAME_CHARS)),
    AfterValidator(partial(require_non_blank_str, label="Organization Team name")),
]
type OrganizationTeamPurpose = Annotated[
    str,
    Field(max_length=int(OrganizationLimitEnum.MAX_TEAM_PURPOSE_CHARS)),
]
type OrganizationTeamRole = Annotated[
    str,
    Field(min_length=1, max_length=int(OrganizationLimitEnum.MAX_ROLE_CHARS)),
    AfterValidator(
        partial(reject_control_chars, allow_newlines=False, label="Organization Team role")
    ),
]
type NonBlankInboxText = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(partial(require_non_blank_str, label="Inbox display text")),
]
