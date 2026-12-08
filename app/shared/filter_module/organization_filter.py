"""Shared query and optional-body filter schemas for Orchestration Organization routes."""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, ConfigDict, Field, JsonValue, model_validator

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBudgetEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import (
    Int64,
    WireUUID,
    parse_wire_uuid,
    require_non_nil_uuid,
)


def _parse_non_nil_canonical_uuid(value: UUID | JsonValue) -> UUID:
    parsed = parse_wire_uuid(value=value)
    if isinstance(value, str) and str(parsed) != value:
        raise ValueError("Organization identity must use canonical lowercase UUID text")
    result = require_non_nil_uuid(value=parsed)
    return result


type _NonNilCanonicalUUID = Annotated[UUID, BeforeValidator(_parse_non_nil_canonical_uuid)]


class TeamListFilter(BaseFilter):
    """Optional bounded query filter for listing Workspace Teams."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional maximum number of Teams to return (1..256).",
            ge=1,
            le=int(OrganizationBudgetEnum.MAX_TEAMS_PER_READ),
        ),
    ] = None


class TeamMemberListFilter(BaseFilter):
    """Optional bounded query filter for listing Team members."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional maximum number of Team members to return (1..256).",
            ge=1,
            le=int(OrganizationBudgetEnum.MAX_TEAM_MEMBERS_PER_READ),
        ),
    ] = None


class LeadershipViewFilter(BaseFilter):
    """Optional scope selector and review-history pagination for Leadership views."""

    activity_id: Annotated[
        _NonNilCanonicalUUID | None,
        Field(
            alias="activityId",
            description="Optional Activity scope UUID (mutually exclusive with teamId).",
        ),
    ] = None
    team_id: Annotated[
        _NonNilCanonicalUUID | None,
        Field(
            alias="teamId",
            description="Optional Team scope UUID (mutually exclusive with activityId).",
        ),
    ] = None
    review_after: Annotated[
        _NonNilCanonicalUUID | None,
        Field(
            alias="reviewAfter",
            description="Optional exclusive review-history cursor UUID.",
        ),
    ] = None
    limit: Annotated[
        int | None,
        Field(
            description="Optional review-history page size (1..64).",
            ge=1,
            le=int(OrganizationBudgetEnum.MAX_LEADERSHIP_HISTORY_LIMIT),
        ),
    ] = None

    @model_validator(mode="after")
    def validate_scope_selector(self) -> LeadershipViewFilter:
        """Reject mutually exclusive Activity and Team scope selectors.

        Args:
            None.
        Return:
            Validated LeadershipViewFilter instance.
        """
        if self.activity_id is not None and self.team_id is not None:
            raise ValueError("activityId and teamId cannot both be set")
        result = self
        return result


class OperatorLeadershipScopeOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for operator leadership commands."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    scope: Annotated[
        JsonObject | None,
        Field(description="Optional Forge workspace query scope."),
    ] = None
    activity_id: Annotated[
        WireUUID | None,
        Field(alias="activityId", description="Optional Activity scope UUID."),
    ] = None
    team_id: Annotated[
        WireUUID | None,
        Field(alias="teamId", description="Optional Team scope UUID."),
    ] = None


class WorkCreditScoresFilter(BaseFilter):
    """Optional observation clock query filter for Workspace WorkCredit scores."""

    now_ms: Annotated[
        Int64 | None,
        Field(
            alias="nowMs",
            ge=0,
            description="Optional observation clock override in Unix milliseconds.",
        ),
    ] = None


class WorkCreditTeamScoresFilter(BaseFilter):
    """Required Team selector and optional observation clock for Team WorkCredit scores."""

    team_id: Annotated[
        _NonNilCanonicalUUID,
        Field(
            alias="teamId",
            description="Required canonical Team UUID.",
        ),
    ]
    now_ms: Annotated[
        Int64 | None,
        Field(
            alias="nowMs",
            ge=0,
            description="Optional observation clock override in Unix milliseconds.",
        ),
    ] = None
