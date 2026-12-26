"""Source-preserving applications for Orchestration Team and Membership contracts."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_team_inner_dto import (
    TeamCreatorDto,
    TeamMemberPageResponseDto,
    TeamMemberRecordDto,
    TeamMemberSummaryDto,
    TeamPageResponseDto,
    TeamRecordDto,
    TeamSummaryDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_team_types import (
    TeamMemberPageResponseDict,
    TeamPageResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamMemberRecordSchema,
    TeamPageResponse,
    TeamRecordSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.organization_filter import (
    TeamListFilter,
    TeamMemberListFilter,
)
from app.shared.ingredient_element.orchestration.organization_enums import (
    TeamMembershipStateEnum,
    TeamStateEnum,
)


def to_team_record_dto(team: TeamRecordSchema) -> TeamRecordDto:
    """Convert one validated TeamWire record into its immutable DTO.

    Args:
        team: Strictly validated source Team record.
    Return:
        Immutable Team record DTO.
    """
    creator = TeamCreatorDto(
        key=team.created_by.key,
        display_name=team.created_by.display_name,
        participation_id=team.created_by.participation_id,
        profile_id=team.created_by.profile_id,
        participant_id=team.created_by.participant_id,
        session_id=team.created_by.session_id,
    )
    result = TeamRecordDto(
        team_id=team.team_id,
        workspace_id=team.workspace_id,
        name=team.name,
        purpose=team.purpose,
        state=TeamStateEnum(team.state),
        revision=team.revision,
        created_by=creator,
        created_at_ms=team.created_at_ms,
        updated_at_ms=team.updated_at_ms,
        formed_at_ms=team.formed_at_ms,
    )
    return result


def to_member_record_dto(
    member: TeamMemberRecordSchema,
    *,
    expected_workspace_id: UUID,
    expected_team_id: UUID,
) -> TeamMemberRecordDto:
    """Convert one TeamMemberWire record fenced to its Workspace (or Organization) and Team.

    Args:
        member: Strictly validated source membership record.
        expected_workspace_id: Path Workspace UUID, or native organizationId.
        expected_team_id: Path Team UUID.
    Return:
        Immutable membership record DTO.
    """
    if member.workspace_id != expected_workspace_id or member.team_id != expected_team_id:
        raise ValueError("Team mutation membership escaped its Workspace or Team path")
    result = TeamMemberRecordDto(
        workspace_id=member.workspace_id,
        team_id=member.team_id,
        participation_id=member.participation_id,
        profile_id=member.profile_id,
        display_name=member.display_name,
        role=member.role,
        persona_skill_id=member.persona_skill_id,
        state=TeamMembershipStateEnum(member.state),
        revision=member.revision,
        joined_at_ms=member.joined_at_ms,
        left_at_ms=member.left_at_ms,
    )
    return result


def _parse_team_page(
    payload: JsonValue,
    *,
    expected_workspace_id: UUID,
) -> TeamPageResponseDict:
    schema = TeamPageResponse.model_validate(payload)
    items: list[TeamSummaryDto] = []
    for item in schema.items:
        if item.workspace_id != expected_workspace_id:
            raise ValueError("Team list response escaped the requested Workspace")
        items.append(
            TeamSummaryDto(
                team_id=item.team_id,
                workspace_id=item.workspace_id,
                name=item.name,
                purpose=item.purpose,
                state=TeamStateEnum(item.state),
                revision=item.revision,
                created_at_ms=item.created_at_ms,
                updated_at_ms=item.updated_at_ms,
                formed_at_ms=item.formed_at_ms,
            )
        )
    result = TeamPageResponseDto(items=tuple(items), truncated=schema.truncated).to_dict()
    return result


def _parse_team_member_page(payload: JsonValue) -> TeamMemberPageResponseDict:
    schema = TeamMemberPageResponse.model_validate(payload)
    items = tuple(
        TeamMemberSummaryDto(
            participation_id=item.participation_id,
            profile_id=item.profile_id,
            role=item.role,
            state=TeamMembershipStateEnum(item.state),
            revision=item.revision,
            joined_at_ms=item.joined_at_ms,
            left_at_ms=item.left_at_ms,
        )
        for item in schema.items
    )
    result = TeamMemberPageResponseDto(items=items, truncated=schema.truncated).to_dict()
    return result


class OrganizationTeamApplication:
    """Coordinate bounded Workspace Team read pages."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization and session headers.
        Return:
            None.
        """
        self._calling = calling

    async def list_teams(
        self,
        *,
        workspace_id: UUID,
        filters: TeamListFilter,
    ) -> OrchestrationOutcomeDto[TeamPageResponseDict]:
        """List bounded Teams belonging to one Workspace.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            filters: Validated optional page limit filter.
        Return:
            Original source HTTP status and typed Team page or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/teams",
            parse_result=partial(_parse_team_page, expected_workspace_id=workspace_id),
            params=filters.to_query_params(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            body=None,
            validate_result_status=None,
        )
        return result

    async def list_team_members(
        self,
        *,
        workspace_id: UUID,
        team_id: UUID,
        filters: TeamMemberListFilter,
    ) -> OrchestrationOutcomeDto[TeamMemberPageResponseDict]:
        """List bounded durable memberships for one Workspace Team.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            filters: Validated optional page limit filter.
        Return:
            Original source HTTP status and typed Team membership page or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/teams/{team_id}/members",
            parse_result=_parse_team_member_page,
            params=filters.to_query_params(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            body=None,
            validate_result_status=None,
        )
        return result
