"""Shared query and optional-body filter schemas for Orchestration Organization routes."""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field, JsonValue

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBudgetEnum,
)
from app.shared.types.wire_scalar_types import (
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
