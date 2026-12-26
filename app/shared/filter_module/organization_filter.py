"""Shared query and optional-body filter schemas for Orchestration Organization routes."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBudgetEnum,
)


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
