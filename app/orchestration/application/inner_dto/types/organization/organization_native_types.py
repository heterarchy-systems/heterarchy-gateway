"""Closed wire dictionaries owned by native Organization internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.organization.organization_team_types import (
    TeamMemberRecordDict,
    TeamRecordDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    OrganizationTeamMaxMembers,
    PositiveOrganizationRevision,
    PositiveTeamRevision,
)


class OrganizationCreateRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization create command."""

    requestId: str
    organizationId: str
    displayName: str
    purpose: str
    orchestratorProfileId: str
    workspaceId: str


class OrganizationArchiveRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization archive command."""

    requestId: str


class OrganizationTeamMemberInputDict(TypedDict, total=True, closed=True):
    """Complete camelCase initial Team member selection."""

    profileId: str
    role: str | None
    personaSkillId: str | None


class OrganizationTeamCreateRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization Team create command."""

    requestId: str
    teamId: str
    name: str
    purpose: str
    maxMembers: OrganizationTeamMaxMembers
    members: list[OrganizationTeamMemberInputDict]


class OrganizationTeamMemberAddRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization Team member add command."""

    requestId: str
    expectedTeamRevision: PositiveTeamRevision
    profileId: str
    role: str | None
    personaSkillId: str | None


class OrganizationTeamMemberRemoveRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization Team member remove command."""

    requestId: str
    expectedTeamRevision: PositiveTeamRevision
    participationId: str


class OrganizationTeamDeleteRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization Team delete command."""

    requestId: str
    expectedTeamRevision: PositiveTeamRevision


class OrganizationOrchestratorDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization Orchestrator dictionary."""

    profileId: str
    participationId: str
    displayName: str | None
    cliEngine: str | None
    modelId: str | None
    reasoningEffort: str | None


class OrganizationDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization dictionary."""

    organizationId: str
    displayName: str
    purpose: str
    state: str
    revision: PositiveOrganizationRevision
    orchestrator: OrganizationOrchestratorDict
    createdAtMs: TimestampMs
    updatedAtMs: TimestampMs
    workspaceId: str | None


class OrganizationCapacityDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization capacity dictionary."""

    teamsUsed: NonNegativeOrganizationCount
    teamsLimit: NonNegativeOrganizationCount
    agentsUsed: NonNegativeOrganizationCount
    agentsLimit: NonNegativeOrganizationCount
    teamMembersLimit: NonNegativeOrganizationCount


class OrganizationTeamLeadershipDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization Team leadership dictionary."""

    state: str
    leaderParticipationId: str | None
    leaderProfileId: str | None
    revision: PositiveOrganizationRevision
    basis: str
    updatedAtMs: TimestampMs


class OrganizationTeamDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization Team dictionary."""

    team: TeamRecordDict
    maxMembers: OrganizationTeamMaxMembers
    leadership: OrganizationTeamLeadershipDict
    members: list[TeamMemberRecordDict]


class OrganizationCreateResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization create response dictionary."""

    organization: OrganizationDict
    replayed: bool


class OrganizationListResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization list response dictionary."""

    organizations: list[OrganizationDict]


class OrganizationLedgerResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization ledger response dictionary."""

    organization: OrganizationDict
    capacity: OrganizationCapacityDict
    teams: list[OrganizationTeamDict]


class OrganizationTeamMutationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization Team mutation response dictionary."""

    team: OrganizationTeamDict
    capacity: OrganizationCapacityDict
    replayed: bool


class OrganizationActivityDict(TypedDict, total=True, closed=True):
    """Complete camelCase Organization activity counts dictionary."""

    runningRuns: NonNegativeOrganizationCount
    openMissions: NonNegativeOrganizationCount
    openGovernance: NonNegativeOrganizationCount
    dispatchedTurns: NonNegativeOrganizationCount


class WorkspaceOrganizationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase workspace Organization read dictionary."""

    workspaceId: str
    organization: OrganizationDict | None
    activity: OrganizationActivityDict | None


class ProjectOrganizationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase project Organization read dictionary."""

    projectId: str
    workspaceId: str
    organization: OrganizationDict | None
    activity: OrganizationActivityDict | None


class WorkspaceOrganizationEntryDict(TypedDict, total=True, closed=True):
    """One active Organization entry in a workspace multi-Organization read."""

    organization: OrganizationDict
    activity: OrganizationActivityDict
    latestWorkTitle: str
    hasActiveWork: bool
    activeTeamCount: NonNegativeOrganizationCount
    totalMemberCount: NonNegativeOrganizationCount


class WorkspaceOrganizationsResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase multi-Organization workspace read dictionary."""

    workspaceId: str
    organizations: list[WorkspaceOrganizationEntryDict]


class ProjectOrganizationsResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase multi-Organization project read dictionary."""

    projectId: str
    workspaceId: str
    organizations: list[WorkspaceOrganizationEntryDict]


class OrganizationDeleteResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase native Organization hard-delete receipt dictionary."""

    organizationId: str
    deleted: bool
    deletedDagRunIds: list[str]
    deletedTeamIds: list[str]
