"""Source-preserving application for native Organization contracts (frozen slice 1)."""

from collections.abc import Mapping
from functools import partial
from uuid import UUID, uuid4

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationActivityDto,
    OrganizationCapacityDto,
    OrganizationCreateCommandDto,
    OrganizationCreateResponseDto,
    OrganizationDeleteResponseDto,
    OrganizationDto,
    OrganizationLedgerResponseDto,
    OrganizationListResponseDto,
    OrganizationOrchestratorDto,
    OrganizationTeamDto,
    OrganizationTeamMutationResponseDto,
    WorkspaceOrganizationDto,
    WorkspaceOrganizationEntryDto,
    WorkspaceOrganizationsDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationArchiveRequestDict,
    OrganizationCreateResponseDict,
    OrganizationDeleteResponseDict,
    OrganizationDict,
    OrganizationLedgerResponseDict,
    OrganizationListResponseDict,
    OrganizationTeamMutationResponseDict,
    WorkspaceOrganizationResponseDict,
    WorkspaceOrganizationsResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_mission_app import to_leadership_dto
from app.orchestration.application.organization.organization_team_app import (
    to_member_record_dto,
    to_team_record_dto,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
    OrganizationTeamCreateRequest,
    OrganizationTeamDeleteRequest,
    OrganizationTeamMemberAddRequest,
    OrganizationTeamMemberRemoveRequest,
    OrganizationTeamRetireRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationActivitySchema,
    OrganizationArchiveResponse,
    OrganizationCapacitySchema,
    OrganizationCreateResponse,
    OrganizationDeleteResponse,
    OrganizationLedgerResponse,
    OrganizationListResponse,
    OrganizationSchema,
    OrganizationTeamMutationResponse,
    OrganizationTeamSchema,
    WorkspaceOrganizationResponse,
    WorkspaceOrganizationsResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    TeamMembershipStateEnum,
)

_ORGANIZATIONS_PATH = "/internal/v1/organizations"
_WORKSPACES_PATH = "/internal/v1/workspaces"
_MUTATION_RESULT_STATUSES = (status.HTTP_200_OK, status.HTTP_201_CREATED)


def to_organization_dto(organization: OrganizationSchema) -> OrganizationDto:
    """Convert one validated native Organization schema into its immutable DTO.

    Args:
        organization: Strictly validated native Organization record.
    Return:
        Immutable native Organization DTO.
    """
    orchestrator = OrganizationOrchestratorDto(
        profile_id=organization.orchestrator.profile_id,
        participation_id=organization.orchestrator.participation_id,
        display_name=organization.orchestrator.display_name,
        cli_engine=organization.orchestrator.cli_engine,
        model_id=organization.orchestrator.model_id,
        reasoning_effort=organization.orchestrator.reasoning_effort,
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
        workspace_id=organization.workspace_id,
    )
    return result


def _to_capacity_dto(capacity: OrganizationCapacitySchema) -> OrganizationCapacityDto:
    """Convert one validated Organization capacity schema into its immutable DTO.

    Args:
        capacity: Validated OrganizationCapacitySchema payload.
    Return:
        Immutable OrganizationCapacityDto instance.
    """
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
    """Fence one Organization Team to its Organization, optional path Team and JOINED members.

    Args:
        team: Validated OrganizationTeamSchema record.
        organization_id: Owning Organization UUID.
        expected_team_id: Optional expected Team UUID for mutations.
    Return:
        Immutable OrganizationTeamDto fenced to organization_id.
    """
    record = team.team
    if record.workspace_id != organization_id:
        raise ValueError("Organization Team escaped its Organization")
    if expected_team_id is not None and record.team_id != expected_team_id:
        raise ValueError("Organization Team mutation answered a different Team")
    if any(member.state != TeamMembershipStateEnum.JOINED for member in team.members):
        raise ValueError("Organization Team members must all be JOINED")
    result = OrganizationTeamDto(
        team=to_team_record_dto(team=record),
        max_members=team.max_members,
        leadership=to_leadership_dto(leadership=team.leadership),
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
    """Parse and convert a native Organization list payload.

    Args:
        payload: Raw JSON payload from Orchestration.
    Return:
        Validated OrganizationListResponseDict.
    """
    schema = OrganizationListResponse.model_validate(payload)
    result = OrganizationListResponseDto(
        organizations=tuple(to_organization_dto(organization=item) for item in schema.organizations)
    ).to_dict()
    return result


def _parse_organization_create(
    payload: JsonValue,
    *,
    command: OrganizationCreateCommandDto,
) -> OrganizationCreateResponseDict:
    """Parse and fence a native Organization creation response against its command.

    Args:
        payload: Raw JSON payload from Orchestration.
        command: Submitted OrganizationCreateCommandDto.
    Return:
        Validated OrganizationCreateResponseDict.
    """
    schema = OrganizationCreateResponse.model_validate(payload)
    organization = schema.organization
    if organization.organization_id != command.organization_id:
        raise ValueError("Organization create answered a different Organization")
    if organization.workspace_id != command.workspace_id:
        raise ValueError("Organization create answered a different workspace")
    # A replay returns the current row, which may since have been archived.
    created = (organization.state, organization.revision, organization.orchestrator.profile_id)
    if not schema.replayed and created != (
        OrganizationStateEnum.ACTIVE,
        1,
        command.orchestrator_profile_id,
    ):
        raise ValueError("A fresh Organization must be ACTIVE at revision 1 with its Orchestrator")
    result = OrganizationCreateResponseDto(
        organization=to_organization_dto(organization=schema.organization),
        replayed=schema.replayed,
    ).to_dict()
    return result


def _to_activity_dto(activity: OrganizationActivitySchema) -> OrganizationActivityDto:
    """Convert validated Organization activity counters into their immutable DTO."""
    result = OrganizationActivityDto(
        running_runs=activity.running_runs,
        open_missions=activity.open_missions,
        open_governance=activity.open_governance,
        dispatched_turns=activity.dispatched_turns,
    )
    return result


def _parse_workspace_read(
    payload: JsonValue,
    *,
    workspace_id: UUID,
) -> WorkspaceOrganizationResponseDict:
    """Parse and fence a workspace Organization lookup response.

    Args:
        payload: Raw JSON payload from Orchestration.
        workspace_id: Expected workspace UUID.
    Return:
        Validated WorkspaceOrganizationResponseDict.
    """
    schema = WorkspaceOrganizationResponse.model_validate(payload)
    if schema.workspace_id != workspace_id:
        raise ValueError("Workspace Organization read answered a different workspace")
    activity = schema.activity
    result = WorkspaceOrganizationDto(
        workspace_id=schema.workspace_id,
        organization=(
            to_organization_dto(organization=schema.organization)
            if schema.organization is not None
            else None
        ),
        activity=(_to_activity_dto(activity=activity) if activity is not None else None),
    ).to_dict()
    return result


def _parse_workspace_organizations(
    payload: JsonValue,
    *,
    workspace_id: UUID,
) -> WorkspaceOrganizationsResponseDict:
    """Parse and fence a multi-Organization workspace lookup response.

    Args:
        payload: Raw JSON payload from Orchestration.
        workspace_id: Expected workspace UUID.
    Return:
        Validated WorkspaceOrganizationsResponseDict.
    """
    schema = WorkspaceOrganizationsResponse.model_validate(payload)
    if schema.workspace_id != workspace_id:
        raise ValueError("Workspace Organizations read answered a different workspace")
    entries = tuple(
        WorkspaceOrganizationEntryDto(
            organization=to_organization_dto(organization=entry.organization),
            activity=_to_activity_dto(activity=entry.activity),
            latest_work_title=entry.latest_work_title,
            has_active_work=entry.has_active_work,
            active_team_count=entry.active_team_count,
            total_member_count=entry.total_member_count,
        )
        for entry in schema.organizations
    )
    result = WorkspaceOrganizationsDto(
        workspace_id=schema.workspace_id,
        organizations=entries,
    ).to_dict()
    return result


def _parse_organization_delete(
    payload: JsonValue,
    *,
    organization_id: UUID,
) -> OrganizationDeleteResponseDict:
    """Parse and fence an authoritative native Organization hard-delete response.

    Args:
        payload: Raw JSON payload from Orchestration.
        organization_id: Expected Organization UUID.
    Return:
        Validated OrganizationDeleteResponseDict.
    """
    schema = OrganizationDeleteResponse.model_validate(payload)
    if schema.organization_id != organization_id:
        raise ValueError("Organization delete answered a different Organization")
    result = OrganizationDeleteResponseDto(
        organization_id=schema.organization_id,
        deleted=schema.deleted,
        deleted_dag_run_ids=tuple(schema.deleted_dag_run_ids),
        deleted_team_ids=tuple(schema.deleted_team_ids),
    ).to_dict()
    return result


def _parse_organization_archive(payload: JsonValue, *, organization_id: UUID) -> OrganizationDict:
    """Parse and verify a native Organization archive response.

    Args:
        payload: Raw JSON payload from Orchestration.
        organization_id: Expected Organization UUID.
    Return:
        Validated archived OrganizationDict.
    """
    schema = OrganizationArchiveResponse.model_validate(payload)
    organization = schema.organization
    if organization.organization_id != organization_id:
        raise ValueError("Organization archive answered a different Organization")
    if organization.state != OrganizationStateEnum.ARCHIVED:
        raise ValueError("Organization archive answered an Organization that is not ARCHIVED")
    result = to_organization_dto(organization=organization).to_dict()
    return result


def _parse_organization_ledger(
    payload: JsonValue,
    *,
    organization_id: UUID,
) -> OrganizationLedgerResponseDict:
    """Parse and fence a native Organization ledger response.

    Args:
        payload: Raw JSON payload from Orchestration.
        organization_id: Expected Organization UUID.
    Return:
        Validated OrganizationLedgerResponseDict.
    """
    schema = OrganizationLedgerResponse.model_validate(payload)
    if schema.organization.organization_id != organization_id:
        raise ValueError("Organization ledger answered a different Organization")
    result = OrganizationLedgerResponseDto(
        organization=to_organization_dto(organization=schema.organization),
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
    """Parse and fence a native Organization Team mutation response.

    Args:
        payload: Raw JSON payload from Orchestration.
        organization_id: Expected Organization UUID.
        team_id: Expected Team UUID.
    Return:
        Validated OrganizationTeamMutationResponseDict.
    """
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
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def create_organization(
        self,
        *,
        request: OrganizationCreateRequest,
        workspace_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationCreateResponseDict]:
        """Create (or replay) one native Organization inside a workspace.

        Args:
            request: Strictly validated Organization create command.
            workspace_id: Workspace the Gateway resolved and provisioned for the project.
        Return:
            Original source HTTP status and typed create result or backend error.
        """
        command = request.to_inner_dto(workspace_id=workspace_id)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/create",
            parse_result=partial(_parse_organization_create, command=command),
            body=command.to_dict(),
            result_statuses=_MUTATION_RESULT_STATUSES,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_workspace_organization(
        self,
        *,
        workspace_id: UUID,
    ) -> OrchestrationOutcomeDto[WorkspaceOrganizationResponseDict]:
        """Read the ACTIVE Organization of one workspace with its activity.

        Args:
            workspace_id: Orchestration workspace UUID.
        Return:
            Original source HTTP status and typed workspace read or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{_WORKSPACES_PATH}/{workspace_id}/organization",
            parse_result=partial(_parse_workspace_read, workspace_id=workspace_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_workspace_organizations(
        self,
        *,
        workspace_id: UUID,
    ) -> OrchestrationOutcomeDto[WorkspaceOrganizationsResponseDict]:
        """Read all ACTIVE Organizations of one workspace ordered newest first.

        Args:
            workspace_id: Orchestration workspace UUID.
        Return:
            Original source HTTP status and typed workspace Organizations list or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{_WORKSPACES_PATH}/{workspace_id}/organizations",
            parse_result=partial(_parse_workspace_organizations, workspace_id=workspace_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def delete_organization(
        self,
        *,
        organization_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationDeleteResponseDict]:
        """Authoritatively hard-delete one native Organization on Orchestration.

        Args:
            organization_id: Canonical Organization UUID.
        Return:
            Original source HTTP status and hard-delete receipt or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="DELETE",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}",
            parse_result=partial(_parse_organization_delete, organization_id=organization_id),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def archive_organization(
        self,
        *,
        organization_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationDict]:
        """Archive one idle native Organization under a fresh request id.

        Args:
            organization_id: Canonical Organization UUID.
        Return:
            Original source HTTP status and the archived Organization or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/archive",
            parse_result=partial(_parse_organization_archive, organization_id=organization_id),
            body=OrganizationArchiveRequestDict(requestId=str(uuid4())),
            result_statuses=(status.HTTP_200_OK,),
            params=None,
            validate_result_status=None,
            workspace_id=None,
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
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def _team_command[BodyValueT](
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        suffix: str,
        body: Mapping[str, BodyValueT],
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Forward one Team command and fence the answered Team identity.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Team identity the answer must carry.
            suffix: Command path below the Organization Teams collection.
            body: Complete camelCase command body.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"{_ORGANIZATIONS_PATH}/{organization_id}/teams/{suffix}",
            parse_result=partial(
                _parse_team_mutation, organization_id=organization_id, team_id=team_id
            ),
            body=body,
            result_statuses=_MUTATION_RESULT_STATUSES,
            params=None,
            validate_result_status=None,
            workspace_id=None,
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
        result = await self._team_command(
            organization_id=organization_id,
            team_id=request.team_id,
            suffix="create",
            body=request.to_inner_dto().to_dict(),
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
        result = await self._team_command(
            organization_id=organization_id,
            team_id=team_id,
            suffix=f"{team_id}/members/add",
            body=request.to_inner_dto().to_dict(),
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
        result = await self._team_command(
            organization_id=organization_id,
            team_id=team_id,
            suffix=f"{team_id}/members/remove",
            body=request.to_inner_dto().to_dict(),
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
        result = await self._team_command(
            organization_id=organization_id,
            team_id=team_id,
            suffix=f"{team_id}/retire",
            body=request.to_inner_dto().to_dict(),
        )
        return result

    async def delete_team(
        self,
        *,
        organization_id: UUID,
        team_id: UUID,
        request: OrganizationTeamDeleteRequest,
    ) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
        """Delete (or replay) one exact native Organization Team revision and free its team slot.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            team_id: Canonical Team UUID from the public route.
            request: Strictly validated Team delete command.
        Return:
            Original source HTTP status and typed Team mutation result or backend error.
        """
        result = await self._team_command(
            organization_id=organization_id,
            team_id=team_id,
            suffix=f"{team_id}/delete",
            body=request.to_inner_dto().to_dict(),
        )
        return result
