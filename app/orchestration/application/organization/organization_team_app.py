"""Source-preserving applications for Orchestration Team and Membership contracts."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_team_inner_dto import (
    TeamCreatorDto,
    TeamMemberPageResponseDto,
    TeamMemberRecordDto,
    TeamMemberSummaryDto,
    TeamMutationReceiptDto,
    TeamMutationResponseDto,
    TeamPageResponseDto,
    TeamRecordDto,
    TeamRetireCommandDto,
    TeamSummaryDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_team_types import (
    TeamMemberPageResponseDict,
    TeamMutationResponseDict,
    TeamPageResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamMemberRecordSchema,
    TeamMutationResponse,
    TeamPageResponse,
    TeamRecordSchema,
    TeamRetireRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.filter_module.organization_filter import (
    TeamListFilter,
    TeamMemberListFilter,
)
from app.shared.ingredient_element.orchestration.organization_enums import (
    TeamMembershipStateEnum,
    TeamStateEnum,
)


def _to_scope_dto(scope: WorkspaceQueryScopeSchema) -> WorkspaceQueryScopeDto:
    result = WorkspaceQueryScopeDto(
        workspace_id=scope.workspace_id,
        location_id=scope.location_id,
        location_revision=scope.location_revision,
        workspace_revision=scope.workspace_revision,
        locator=scope.locator,
    )
    return result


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


def _parse_team_retire_response(
    payload: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_team_id: UUID,
    expected_request: TeamRetireRequest,
) -> TeamMutationResponseDict:
    schema = TeamMutationResponse.model_validate(payload)
    if (
        schema.scope != expected_request.scope
        or schema.request_id != expected_request.request_id
        or schema.team_id != expected_team_id
        or schema.mutation.team.workspace_id != expected_workspace_id
        or schema.mutation.team.team_id != expected_team_id
    ):
        raise ValueError("Team retire response violates its source scope or identity fence")
    membership = (
        to_member_record_dto(
            member=schema.mutation.membership,
            expected_workspace_id=expected_workspace_id,
            expected_team_id=expected_team_id,
        )
        if schema.mutation.membership is not None
        else None
    )
    initial_members = tuple(
        to_member_record_dto(
            member=member,
            expected_workspace_id=expected_workspace_id,
            expected_team_id=expected_team_id,
        )
        for member in schema.mutation.initial_members
    )
    receipt = TeamMutationReceiptDto(
        team=to_team_record_dto(team=schema.mutation.team),
        membership=membership,
        initial_members=initial_members,
        created=schema.mutation.created,
        replayed=schema.mutation.replayed,
    )
    result = TeamMutationResponseDto(
        scope=_to_scope_dto(scope=schema.scope),
        request_id=schema.request_id,
        team_id=schema.team_id,
        mutation=receipt,
    ).to_dict()
    return result


class OrganizationTeamApplication:
    """Coordinate Team read pages and operator Team retirement."""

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
        )
        return result

    async def retire_team(
        self,
        *,
        workspace_id: UUID,
        team_id: UUID,
        request: TeamRetireRequest,
    ) -> OrchestrationOutcomeDto[TeamMutationResponseDict]:
        """Retire one exact Team revision under operator authority.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated Team retirement command.
        Return:
            Original source HTTP status and immutable Team mutation receipt or backend error.
        """
        if (
            request.scope.workspace_id != workspace_id
            or request.team_id != team_id
            or request.scope.location_id.int == 0
        ):
            raise OrchestrationExcept(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="orchestration_invalid_request",
                message="Team retire scope or teamId does not match the route path",
                retryable=False,
                workspace_id=workspace_id,
            )
        command = TeamRetireCommandDto(
            scope=_to_scope_dto(scope=request.scope),
            request_id=request.request_id,
            team_id=request.team_id,
            expected_team_revision=request.expected_team_revision,
        )
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"/internal/v1/workspaces/{workspace_id}/teams/{team_id}/retire",
            parse_result=partial(
                _parse_team_retire_response,
                expected_workspace_id=workspace_id,
                expected_team_id=team_id,
                expected_request=request,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result
