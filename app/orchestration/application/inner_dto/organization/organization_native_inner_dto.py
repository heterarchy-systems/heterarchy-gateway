"""Immutable DTOs for native Organization commands and projections."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.organization.organization_team_inner_dto import (
    TeamMemberRecordDto,
    TeamRecordDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationActivityDict,
    OrganizationCapacityDict,
    OrganizationCreateRequestDict,
    OrganizationCreateResponseDict,
    OrganizationDeleteResponseDict,
    OrganizationDict,
    OrganizationLedgerResponseDict,
    OrganizationListResponseDict,
    OrganizationOrchestratorDict,
    OrganizationTeamCreateRequestDict,
    OrganizationTeamDict,
    OrganizationTeamLeadershipDict,
    OrganizationTeamMemberAddRequestDict,
    OrganizationTeamMemberInputDict,
    OrganizationTeamMemberRemoveRequestDict,
    OrganizationTeamMutationResponseDict,
    OrganizationTeamRetireRequestDict,
    WorkspaceOrganizationEntryDict,
    WorkspaceOrganizationResponseDict,
    WorkspaceOrganizationsResponseDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    OrganizationTeamMaxMembers,
    PositiveOrganizationRevision,
    PositiveTeamRevision,
)
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    OrganizationTeamLeadershipBasisEnum,
    OrganizationTeamLeadershipStateEnum,
)


def _optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCreateCommandDto:
    """Immutable native Organization create command."""

    request_id: UUID
    organization_id: UUID
    display_name: str
    purpose: str
    orchestrator_profile_id: UUID
    workspace_id: UUID

    def to_dict(self) -> OrganizationCreateRequestDict:
        """Serialize the create command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization create request dictionary.
        """
        result = OrganizationCreateRequestDict(
            requestId=str(self.request_id),
            organizationId=str(self.organization_id),
            displayName=self.display_name,
            purpose=self.purpose,
            orchestratorProfileId=str(self.orchestrator_profile_id),
            workspaceId=str(self.workspace_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamMemberInputDto:
    """Immutable initial Team member selection."""

    profile_id: UUID
    role: str | None
    persona_skill_id: str | None

    def to_dict(self) -> OrganizationTeamMemberInputDict:
        """Serialize the member selection with explicit nullable role and personaSkillId.

        Args:
            None.
        Return:
            Complete camelCase member selection dictionary.
        """
        result = OrganizationTeamMemberInputDict(
            profileId=str(self.profile_id),
            role=self.role,
            personaSkillId=self.persona_skill_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamCreateCommandDto:
    """Immutable native Organization Team create command."""

    request_id: UUID
    team_id: UUID
    name: str
    purpose: str
    max_members: OrganizationTeamMaxMembers
    members: tuple[OrganizationTeamMemberInputDto, ...]

    def to_dict(self) -> OrganizationTeamCreateRequestDict:
        """Serialize the Team create command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team create request dictionary.
        """
        result = OrganizationTeamCreateRequestDict(
            requestId=str(self.request_id),
            teamId=str(self.team_id),
            name=self.name,
            purpose=self.purpose,
            maxMembers=self.max_members,
            members=[member.to_dict() for member in self.members],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamMemberAddCommandDto:
    """Immutable native Organization Team member add command."""

    request_id: UUID
    expected_team_revision: PositiveTeamRevision
    profile_id: UUID
    role: str | None
    persona_skill_id: str | None

    def to_dict(self) -> OrganizationTeamMemberAddRequestDict:
        """Serialize the member add command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase member add request dictionary.
        """
        result = OrganizationTeamMemberAddRequestDict(
            requestId=str(self.request_id),
            expectedTeamRevision=self.expected_team_revision,
            profileId=str(self.profile_id),
            role=self.role,
            personaSkillId=self.persona_skill_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamMemberRemoveCommandDto:
    """Immutable native Organization Team member remove command."""

    request_id: UUID
    expected_team_revision: PositiveTeamRevision
    participation_id: UUID

    def to_dict(self) -> OrganizationTeamMemberRemoveRequestDict:
        """Serialize the member remove command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase member remove request dictionary.
        """
        result = OrganizationTeamMemberRemoveRequestDict(
            requestId=str(self.request_id),
            expectedTeamRevision=self.expected_team_revision,
            participationId=str(self.participation_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamRetireCommandDto:
    """Immutable native Organization Team retire command."""

    request_id: UUID
    expected_team_revision: PositiveTeamRevision

    def to_dict(self) -> OrganizationTeamRetireRequestDict:
        """Serialize the Team retire command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team retire request dictionary.
        """
        result = OrganizationTeamRetireRequestDict(
            requestId=str(self.request_id),
            expectedTeamRevision=self.expected_team_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationOrchestratorDto:
    """Immutable Organization Orchestrator identity."""

    profile_id: UUID
    participation_id: UUID
    display_name: str | None
    cli_engine: str | None
    model_id: str | None
    reasoning_effort: str | None

    def to_dict(self) -> OrganizationOrchestratorDict:
        """Serialize the Orchestrator identity using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Orchestrator dictionary.
        """
        result = OrganizationOrchestratorDict(
            profileId=str(self.profile_id),
            participationId=str(self.participation_id),
            displayName=self.display_name,
            cliEngine=self.cli_engine,
            modelId=self.model_id,
            reasoningEffort=self.reasoning_effort,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationDto:
    """Immutable native Organization record."""

    organization_id: UUID
    display_name: str
    purpose: str
    state: OrganizationStateEnum
    revision: PositiveOrganizationRevision
    orchestrator: OrganizationOrchestratorDto
    created_at_ms: TimestampMs
    updated_at_ms: TimestampMs
    workspace_id: UUID | None

    def to_dict(self) -> OrganizationDict:
        """Serialize the Organization using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization dictionary.
        """
        result = OrganizationDict(
            organizationId=str(self.organization_id),
            displayName=self.display_name,
            purpose=self.purpose,
            state=self.state.value,
            revision=self.revision,
            orchestrator=self.orchestrator.to_dict(),
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
            workspaceId=_optional_uuid(value=self.workspace_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCapacityDto:
    """Immutable Organization hard-cap usage."""

    teams_used: NonNegativeOrganizationCount
    teams_limit: NonNegativeOrganizationCount
    agents_used: NonNegativeOrganizationCount
    agents_limit: NonNegativeOrganizationCount
    team_members_limit: NonNegativeOrganizationCount

    def to_dict(self) -> OrganizationCapacityDict:
        """Serialize the capacity usage using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase capacity dictionary.
        """
        result = OrganizationCapacityDict(
            teamsUsed=self.teams_used,
            teamsLimit=self.teams_limit,
            agentsUsed=self.agents_used,
            agentsLimit=self.agents_limit,
            teamMembersLimit=self.team_members_limit,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamLeadershipDto:
    """Immutable native Organization Team leadership state."""

    state: OrganizationTeamLeadershipStateEnum
    leader_participation_id: UUID | None
    leader_profile_id: UUID | None
    revision: PositiveOrganizationRevision
    basis: OrganizationTeamLeadershipBasisEnum
    updated_at_ms: TimestampMs

    def to_dict(self) -> OrganizationTeamLeadershipDict:
        """Serialize the leadership state using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase leadership dictionary.
        """
        result = OrganizationTeamLeadershipDict(
            state=self.state.value,
            leaderParticipationId=_optional_uuid(value=self.leader_participation_id),
            leaderProfileId=_optional_uuid(value=self.leader_profile_id),
            revision=self.revision,
            basis=self.basis.value,
            updatedAtMs=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamDto:
    """Immutable native Organization Team projection."""

    team: TeamRecordDto
    max_members: OrganizationTeamMaxMembers
    leadership: OrganizationTeamLeadershipDto
    members: tuple[TeamMemberRecordDto, ...]

    def to_dict(self) -> OrganizationTeamDict:
        """Serialize the Team projection using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization Team dictionary.
        """
        result = OrganizationTeamDict(
            team=self.team.to_dict(),
            maxMembers=self.max_members,
            leadership=self.leadership.to_dict(),
            members=[member.to_dict() for member in self.members],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCreateResponseDto:
    """Immutable Organization create result."""

    organization: OrganizationDto
    replayed: bool

    def to_dict(self) -> OrganizationCreateResponseDict:
        """Serialize the create result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase create response dictionary.
        """
        result = OrganizationCreateResponseDict(
            organization=self.organization.to_dict(),
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationListResponseDto:
    """Immutable bounded Organization list."""

    organizations: tuple[OrganizationDto, ...]

    def to_dict(self) -> OrganizationListResponseDict:
        """Serialize the Organization list using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase list response dictionary.
        """
        result = OrganizationListResponseDict(
            organizations=[item.to_dict() for item in self.organizations],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationLedgerResponseDto:
    """Immutable Organization ledger."""

    organization: OrganizationDto
    capacity: OrganizationCapacityDto
    teams: tuple[OrganizationTeamDto, ...]

    def to_dict(self) -> OrganizationLedgerResponseDict:
        """Serialize the ledger using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase ledger response dictionary.
        """
        result = OrganizationLedgerResponseDict(
            organization=self.organization.to_dict(),
            capacity=self.capacity.to_dict(),
            teams=[team.to_dict() for team in self.teams],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationTeamMutationResponseDto:
    """Immutable Organization Team mutation result."""

    team: OrganizationTeamDto
    capacity: OrganizationCapacityDto
    replayed: bool

    def to_dict(self) -> OrganizationTeamMutationResponseDict:
        """Serialize the Team mutation result using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team mutation response dictionary.
        """
        result = OrganizationTeamMutationResponseDict(
            team=self.team.to_dict(),
            capacity=self.capacity.to_dict(),
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationActivityDto:
    """Immutable counts of an Organization's running work and open governance."""

    running_runs: NonNegativeOrganizationCount
    open_missions: NonNegativeOrganizationCount
    open_governance: NonNegativeOrganizationCount
    dispatched_turns: NonNegativeOrganizationCount

    def to_dict(self) -> OrganizationActivityDict:
        """Serialize the activity counts using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase activity dictionary.
        """
        result = OrganizationActivityDict(
            runningRuns=self.running_runs,
            openMissions=self.open_missions,
            openGovernance=self.open_governance,
            dispatchedTurns=self.dispatched_turns,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceOrganizationDto:
    """Immutable ACTIVE Organization of one workspace with its activity, or none."""

    workspace_id: UUID
    organization: OrganizationDto | None
    activity: OrganizationActivityDto | None

    def to_dict(self) -> WorkspaceOrganizationResponseDict:
        """Serialize the workspace read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase workspace Organization dictionary.
        """
        result = WorkspaceOrganizationResponseDict(
            workspaceId=str(self.workspace_id),
            organization=self.organization.to_dict() if self.organization is not None else None,
            activity=self.activity.to_dict() if self.activity is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceOrganizationEntryDto:
    """Immutable active Organization entry in a multi-Organization workspace read."""

    organization: OrganizationDto
    activity: OrganizationActivityDto
    latest_work_title: str
    has_active_work: bool
    active_team_count: NonNegativeOrganizationCount
    total_member_count: NonNegativeOrganizationCount

    def to_dict(self) -> WorkspaceOrganizationEntryDict:
        """Serialize the workspace Organization entry using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase workspace Organization entry dictionary.
        """
        result = WorkspaceOrganizationEntryDict(
            organization=self.organization.to_dict(),
            activity=self.activity.to_dict(),
            latestWorkTitle=self.latest_work_title,
            hasActiveWork=self.has_active_work,
            activeTeamCount=self.active_team_count,
            totalMemberCount=self.total_member_count,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceOrganizationsDto:
    """Immutable list of ACTIVE Organizations linked to one workspace."""

    workspace_id: UUID
    organizations: tuple[WorkspaceOrganizationEntryDto, ...]

    def to_dict(self) -> WorkspaceOrganizationsResponseDict:
        """Serialize the multi-Organization workspace read using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase workspace Organizations dictionary.
        """
        result = WorkspaceOrganizationsResponseDict(
            workspaceId=str(self.workspace_id),
            organizations=[entry.to_dict() for entry in self.organizations],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationDeleteResponseDto:
    """Immutable native Organization hard-delete receipt."""

    organization_id: UUID
    deleted: bool
    deleted_dag_run_ids: tuple[UUID, ...]
    deleted_team_ids: tuple[UUID, ...]

    def to_dict(self) -> OrganizationDeleteResponseDict:
        """Serialize the Organization hard-delete receipt using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Organization delete receipt dictionary.
        """
        result = OrganizationDeleteResponseDict(
            organizationId=str(self.organization_id),
            deleted=self.deleted,
            deletedDagRunIds=[str(item) for item in self.deleted_dag_run_ids],
            deletedTeamIds=[str(item) for item in self.deleted_team_ids],
        )
        return result
