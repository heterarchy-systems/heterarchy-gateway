"""Source-preserving application for native Organization contracts (frozen slice 1)."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationCapacityDto,
    OrganizationCreateResponseDto,
    OrganizationDto,
    OrganizationLedgerResponseDto,
    OrganizationListResponseDto,
    OrganizationOrchestratorDto,
    OrganizationTeamDto,
    OrganizationTeamLeadershipDto,
    OrganizationTeamMutationResponseDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationCreateResponseDict,
    OrganizationLedgerResponseDict,
    OrganizationListResponseDict,
    OrganizationTeamMutationResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_team_app import (
    to_member_record_dto,
    to_team_record_dto,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
    OrganizationTeamCreateRequest,
    OrganizationTeamMemberAddRequest,
    OrganizationTeamMemberRemoveRequest,
    OrganizationTeamRetireRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationCapacitySchema,
    OrganizationCreateResponse,
    OrganizationLedgerResponse,
    OrganizationListResponse,
    OrganizationSchema,
    OrganizationTeamMutationResponse,
    OrganizationTeamSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    OrganizationTeamLeadershipBasisEnum,
    OrganizationTeamLeadershipStateEnum,
    TeamMembershipStateEnum,
)

_ORGANIZATIONS_PATH = "/internal/v1/organizations"
_MUTATION_RESULT_STATUSES = (status.HTTP_200_OK, status.HTTP_201_CREATED)


def _to_organization_dto(organization: OrganizationSchema) -> OrganizationDto:
    orchestrator = OrganizationOrchestratorDto(
        profile_id=organization.orchestrator.profile_id,
        participation_id=organization.orchestrator.participation_id,
        display_name=organization.orchestrator.display_name,
    )
    result = OrganizationDto(
        organization_id=organization.organization_id,
        display_name=organization.display_name,
        purpose=organization.purpose,
        state=OrganizationStateEnum(organization.state),
        revision=organization.revision,
        orchestrator=orchestrator,
        created_at_ms=organization.created_at_ms,
        updated_at_ms=organization.updated_at_ms,
    )
    return result


def _to_capacity_dto(capacity: OrganizationCapacitySchema) -> OrganizationCapacityDto:
    result = OrganizationCapacityDto(
        teams_used=capacity.teams_used,
        teams_limit=capacity.teams_limit,
        agents_used=capacity.agents_used,
        agents_limit=capacity.agents_limit,
        team_members_limit=capacity.team_members_limit,
    )
    return result


def _to_team_dto(
    team: OrganizationTeamSchema,
    *,
    organization_id: UUID,
    expected_team_id: UUID | None,
) -> OrganizationTeamDto:
    """Fence one Organization Team to its Organization, optional path Team and JOINED members."""
    record = team.team
    if record.workspace_id != organization_id:
        raise ValueError("Organization Team escaped its Organization")
    if expected_team_id is not None and record.team_id != expected_team_id:
        raise ValueError("Organization Team mutation answered a different Team")
    if any(member.state != TeamMembershipStateEnum.JOINED for member in team.members):
        raise ValueError("Organization Team members must all be JOINED")
    leadership = OrganizationTeamLeadershipDto(
        state=OrganizationTeamLeadershipStateEnum(team.leadership.state),
        leader_participation_id=team.leadership.leader_participation_id,
        leader_profile_id=team.leadership.leader_profile_id,
        revision=team.leadership.revision,
        basis=OrganizationTeamLeadershipBasisEnum(team.leadership.basis),
        updated_at_ms=team.leadership.updated_at_ms,
    )
    result = OrganizationTeamDto(
        team=to_team_record_dto(team=record),
        max_members=team.max_members,
        leadership=leadership,
        members=tuple(
            to_member_record_dto(
                member=member,
                expected_workspace_id=organization_id,
                expected_team_id=record.team_id,
            )
            for member in team.members
        ),
    )
    return result


def _parse_organization_list(payload: JsonValue) -> OrganizationListResponseDict:
    schema = OrganizationListResponse.model_validate(payload)
    result = OrganizationListResponseDto(
        organizations=tuple(
            _to_organization_dto(organization=item) for item in schema.organizations
        )
    ).to_dict()
    return result


def _parse_organization_create(
    payload: JsonValue,
    *,
    expected_request: OrganizationCreateRequest,
) -> OrganizationCreateResponseDict:
    schema = OrganizationCreateResponse.model_validate(payload)
    if schema.organization.organization_id != expected_request.organization_id:
        raise ValueError("Organization create answered a different Organization")
    result = OrganizationCreateResponseDto(
        organization=_to_organization_dto(organization=schema.organization),
        replayed=schema.replayed,
    ).to_dict()
    return result


def _parse_organization_ledger(
    payload: JsonValue,
    *,
    organization_id: UUID,
) -> OrganizationLedgerResponseDict:
    schema = OrganizationLedgerResponse.model_validate(payload)
    if schema.organization.organization_id != organization_id:
        raise ValueError("Organization ledger answered a different Organization")
    result = OrganizationLedgerResponseDto(
        organization=_to_organization_dto(organization=schema.organization),
        capacity=_to_capacity_dto(capacity=schema.capacity),
        teams=tuple(
            _to_team_dto(team=team, organization_id=organization_id, expected_team_id=None)
            for team in schema.teams
        ),
    ).to_dict()
    return result


def _parse_team_mutation(
    payload: JsonValue,
    *,
    organization_id: UUID,
    team_id: UUID,
) -> OrganizationTeamMutationResponseDict:
    schema = OrganizationTeamMutationResponse.model_validate(payload)
    result = OrganizationTeamMutationResponseDto(
        team=_to_team_dto(
            team=schema.team,
            organization_id=organization_id,
            expected_team_id=team_id,
        ),
        capacity=_to_capacity_dto(capacity=schema.capacity),
        replayed=schema.replayed,
    ).to_dict()
    return result


class OrganizationNativeApplication:
    """Forward native Organization reads and idempotent mutations to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def list_organizations(self) -> OrchestrationOutcomeDto[OrganizationListResponseDict]:
        """List native Organizations (ACTIVE and ARCHIVED).

        Args:
            None.
        Return:
            Original source HTTP status and typed Organization list or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_ORGANIZATIONS_PATH,
            parse_result=_parse_organization_list,
            result_statuses=(status.HTTP_200_OK,),
        )
        return result

    async def create_organization(
        self,
        *,
        request: OrganizationCreateRequest,
    ) -> OrchestrationOutcomeDto[OrganizationCreateResponseDict]:
        """Create (or replay) one native Organization.

        Args:
            request: Strictly validated Organization create command.
        Return:
            Original source HTTP status and typed create result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/create",
            parse_result=partial(_parse_organization_create, expected_request=request),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result

    async def fetch_ledger(
        self,
        *,
        organization_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationLedgerResponseDict]:
        """Read one native Organization with capacity usage and every Team.

        Args:
            organization_id: Canonical Organization UUID from the public route.
        Return:
            Original source HTTP status and typed ledger or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/ledger",
            parse_result=partial(_parse_organization_ledger, organization_id=organization_id),
            result_statuses=(status.HTTP_200_OK,),
        )
        return result

    async def create_team(
        self,
        *,
        organization_id: UUID,
        request: OrganizationTeamCreateRequest,
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Form (or replay) one native Organization Team.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            request: Strictly validated Team create command.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/create",
            parse_result=partial(
                _parse_team_mutation,
                organization_id=organization_id,
                team_id=request.team_id,
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result

    async def add_team_member(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationTeamMemberAddRequest,
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Add (or replay) one member to an exact Team revision.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated member add command.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{team_id}/members/add",
            parse_result=partial(
                _parse_team_mutation, organization_id=organization_id, team_id=team_id
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result

    async def remove_team_member(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationTeamMemberRemoveRequest,
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Remove (or replay) one joined member from an exact Team revision.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated member remove command.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{team_id}/members/remove",
            parse_result=partial(
                _parse_team_mutation, organization_id=organization_id, team_id=team_id
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result

    async def retire_team(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationTeamRetireRequest,
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Retire (or replay) one exact native Organization Team revision.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated Team retire command.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{team_id}/retire",
            parse_result=partial(
                _parse_team_mutation, organization_id=organization_id, team_id=team_id
            ),
            body=request.to_inner_dto().to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
        )
        return result
