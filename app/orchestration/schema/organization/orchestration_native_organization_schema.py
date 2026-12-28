"""Strict response contracts for native Organization routes (frozen slice-1 contract)."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberRecordSchema,
    TeamRecordSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    NonNilCanonicalOrganizationUUID,
    OrganizationState,
    OrganizationTeamLeadershipBasis,
    OrganizationTeamLeadershipState,
    OrganizationTeamMaxMembers,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    OrganizationTeamLeadershipStateEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_ORCHESTRATOR_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("cliEngine", None),
    ("modelId", None),
    ("reasoningEffort", None),
)


class OrganizationOrchestratorSchema(StrictSchemaModel):
    """The single Orchestrator Agent Profile coordinating one native Organization."""

    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Global Agent Profile UUID of the Orchestrator."),
    ]
    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Orchestrator participation UUID."),
    ]
    display_name: Annotated[
        str | None,
        Field(alias="displayName", description="Optional Orchestrator display name decoration."),
    ]
    cli_engine: Annotated[
        str | None,
        Field(alias="cliEngine", description="Optional resolved Orchestrator CLI engine."),
    ]
    model_id: Annotated[
        str | None,
        Field(alias="modelId", description="Optional resolved Orchestrator model identifier."),
    ]
    reasoning_effort: Annotated[
        str | None,
        Field(
            alias="reasoningEffort",
            description="Optional resolved Orchestrator reasoning effort.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for additive runtime preference keys when omitted.

        Args:
            value: Unvalidated Orchestrator wire payload.
        Return:
            Normalized payload with explicit nullable execution-preference keys.
        """
        result = fill_optional_wire_keys(value=value, defaults=_ORCHESTRATOR_OPTIONAL_KEYS)
        return result


class OrganizationSchema(StrictSchemaModel):
    """One native Organization record (OrganizationWire)."""

    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    display_name: Annotated[
        str,
        Field(alias="displayName", description="Organization display name."),
    ]
    purpose: Annotated[str, Field(description="Organization purpose text.")]
    state: Annotated[OrganizationState, Field(description="Organization lifecycle state.")]
    revision: Annotated[PositiveOrganizationRevision, Field(description="Organization revision.")]
    orchestrator: Annotated[
        OrganizationOrchestratorSchema,
        Field(description="The single Orchestrator of this Organization."),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation time in Unix milliseconds."),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Update time in Unix milliseconds."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="workspaceId",
            description="Workspace the Organization lives in; null only before project-first.",
        ),
    ]


class OrganizationCapacitySchema(StrictSchemaModel):
    """Hard-cap usage of one native Organization (OrganizationCapacityWire)."""

    teams_used: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="teamsUsed", description="Teams counted against the cap."),
    ]
    teams_limit: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="teamsLimit", description="Team cap per Organization."),
    ]
    agents_used: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="agentsUsed", description="Unique agents counted, Orchestrator included."),
    ]
    agents_limit: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="agentsLimit", description="Unique agent cap per Organization."),
    ]
    team_members_limit: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="teamMembersLimit", description="Member cap per Team."),
    ]


class OrganizationTeamLeadershipSchema(StrictSchemaModel):
    """Leadership state of one native Organization Team."""

    state: Annotated[
        OrganizationTeamLeadershipState,
        Field(description="LEADERLESS until a Team Leader exists, then ACTIVE."),
    ]
    leader_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderParticipationId", description="Leader participation UUID."),
    ]
    leader_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderProfileId", description="Leader Agent Profile UUID."),
    ]
    revision: Annotated[PositiveOrganizationRevision, Field(description="Leadership revision.")]
    basis: Annotated[
        OrganizationTeamLeadershipBasis,
        Field(description="Reason the current leadership state was recorded."),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Leadership update time in Unix milliseconds."),
    ]

    @model_validator(mode="after")
    def validate_leader_presence(self) -> Self:
        """Require both leader identities to be null exactly when the Team is LEADERLESS.

        Args:
            None.
        Return:
            Validated leadership projection.
        """
        leaderless = self.state == OrganizationTeamLeadershipStateEnum.LEADERLESS
        leader_ids = (self.leader_participation_id, self.leader_profile_id)
        if leader_ids.count(None) != (2 if leaderless else 0):
            raise ValueError("Leader identities must both be null exactly when LEADERLESS")
        result = self
        return result


class OrganizationTeamSchema(StrictSchemaModel):
    """One native Organization Team with leadership and joined members."""

    team: Annotated[
        TeamRecordSchema,
        Field(description="Existing Team record; workspaceId carries the organizationId."),
    ]
    max_members: Annotated[
        OrganizationTeamMaxMembers,
        Field(alias="maxMembers", description="Team member capacity (2..=8)."),
    ]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Current Team leadership state."),
    ]
    members: Annotated[
        list[TeamMemberRecordSchema],
        Field(description="Currently joined Team members."),
    ]


class OrganizationCreateResponse(StrictSchemaModel):
    """Native Organization create result or idempotent replay."""

    organization: Annotated[OrganizationSchema, Field(description="Created Organization.")]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationListResponse(StrictSchemaModel):
    """Bounded list of native Organizations (ACTIVE and ARCHIVED)."""

    organizations: Annotated[
        list[OrganizationSchema],
        Field(description="Native Organization records."),
    ]


class OrganizationLedgerResponse(StrictSchemaModel):
    """One native Organization with capacity usage and every Team."""

    organization: Annotated[OrganizationSchema, Field(description="Organization record.")]
    capacity: Annotated[OrganizationCapacitySchema, Field(description="Hard-cap usage.")]
    teams: Annotated[
        list[OrganizationTeamSchema],
        Field(description="Organization Teams."),
    ]


class OrganizationTeamMutationResponse(StrictSchemaModel):
    """Native Organization Team mutation result or idempotent replay."""

    team: Annotated[OrganizationTeamSchema, Field(description="Post-mutation Team.")]
    capacity: Annotated[
        OrganizationCapacitySchema,
        Field(description="Post-mutation Organization capacity usage."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationTeamAlreadyDeletedResponse(StrictSchemaModel):
    """Receipt for a repeated delete: the Team is gone, so there is no Team record to return."""

    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Organization that does not hold the Team."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Team that is already deleted."),
    ]
    deleted: Annotated[Literal[True], Field(description="Always true: the Team does not exist.")]


class OrganizationArchiveResponse(StrictSchemaModel):
    """Native Organization archive result or idempotent replay."""

    organization: Annotated[OrganizationSchema, Field(description="Archived Organization.")]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationActivitySchema(StrictSchemaModel):
    """Running work and open governance that keep an Organization busy."""

    running_runs: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="runningRuns", description="Staffed runs that are not terminal."),
    ]
    open_missions: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="openMissions", description="OPEN missions."),
    ]
    open_governance: Annotated[
        NonNegativeOrganizationCount,
        Field(
            alias="openGovernance", description="OPEN governance records and PENDING replacements."
        ),
    ]
    dispatched_turns: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="dispatchedTurns", description="DISPATCHED governance turns."),
    ]


def _require_workspace_link(
    *,
    workspace_id: UUID,
    organization: OrganizationSchema | None,
    activity: OrganizationActivitySchema | None,
) -> None:
    """Require activity exactly with an Organization that is ACTIVE in this workspace."""
    if (organization is None) != (activity is None):
        raise ValueError("activity must be present exactly when organization is present")
    if organization is not None and (
        organization.workspace_id != workspace_id
        or organization.state != OrganizationStateEnum.ACTIVE
    ):
        raise ValueError("A workspace Organization must be ACTIVE and linked to that workspace")


class WorkspaceOrganizationResponse(StrictSchemaModel):
    """The ACTIVE Organization linked to one workspace with its activity, or none."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Orchestration workspace UUID."),
    ]
    organization: Annotated[
        OrganizationSchema | None,
        Field(description="ACTIVE Organization linked to the workspace, or null."),
    ]
    activity: Annotated[
        OrganizationActivitySchema | None,
        Field(description="Activity of the Organization; null exactly when it is null."),
    ]

    @model_validator(mode="after")
    def validate_workspace_link(self) -> Self:
        """Apply the single-response Organization link rules.

        Args:
            None.
        Return:
            Validated workspace Organization read.
        """
        _require_workspace_link(
            workspace_id=self.workspace_id,
            organization=self.organization,
            activity=self.activity,
        )
        result = self
        return result


class ProjectOrganizationResponse(StrictSchemaModel):
    """The ACTIVE Organization of one Console project with its activity, or none."""

    project_id: Annotated[
        str,
        Field(alias="projectId", description="Console project identifier as requested."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="workspaceId",
            description="Orchestration workspace of the project: adopted id, else project id.",
        ),
    ]
    organization: Annotated[
        OrganizationSchema | None,
        Field(description="ACTIVE Organization of the project, or null."),
    ]
    activity: Annotated[
        OrganizationActivitySchema | None,
        Field(description="Activity of the Organization; null exactly when it is null."),
    ]

    @model_validator(mode="after")
    def validate_workspace_link(self) -> Self:
        """Apply the single-response Organization link rules.

        Args:
            None.
        Return:
            Validated project Organization read.
        """
        _require_workspace_link(
            workspace_id=self.workspace_id,
            organization=self.organization,
            activity=self.activity,
        )
        result = self
        return result


class WorkspaceOrganizationEntrySchema(StrictSchemaModel):
    """One active Organization entry linked to a workspace with activity and work metadata."""

    organization: Annotated[
        OrganizationSchema,
        Field(description="ACTIVE Organization record linked to this workspace."),
    ]
    activity: Annotated[
        OrganizationActivitySchema,
        Field(description="Running work and open governance counters."),
    ]
    latest_work_title: Annotated[
        str,
        Field(
            alias="latestWorkTitle",
            description="Human-readable title of latest collab/DAG/mission or display name.",
        ),
    ]
    has_active_work: Annotated[
        bool,
        Field(alias="hasActiveWork", description="True when the Organization has active work."),
    ]
    active_team_count: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="activeTeamCount", description="Count of teams."),
    ]
    total_member_count: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="totalMemberCount", description="Total joined team member count."),
    ]


class WorkspaceOrganizationsResponse(StrictSchemaModel):
    """All ACTIVE Organizations linked to one workspace, ordered newest first."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Orchestration workspace UUID."),
    ]
    organizations: Annotated[
        list[WorkspaceOrganizationEntrySchema],
        Field(description="ACTIVE Organizations linked to this workspace."),
    ]

    @model_validator(mode="after")
    def validate_workspace_links(self) -> Self:
        """Require every listed Organization to be ACTIVE and linked to this workspace.

        Args:
            None.
        Return:
            Validated multi-Organization workspace listing.
        """
        for entry in self.organizations:
            _require_workspace_link(
                workspace_id=self.workspace_id,
                organization=entry.organization,
                activity=entry.activity,
            )
        result = self
        return result


class ProjectOrganizationsResponse(StrictSchemaModel):
    """All ACTIVE Organizations of one Console project with activity and live work titles."""

    project_id: Annotated[
        str,
        Field(alias="projectId", description="Console project identifier as requested."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="workspaceId",
            description="Orchestration workspace of the project: adopted id, else project id.",
        ),
    ]
    organizations: Annotated[
        list[WorkspaceOrganizationEntrySchema],
        Field(description="ACTIVE Organizations of the project, ordered newest first."),
    ]

    @model_validator(mode="after")
    def validate_workspace_links(self) -> Self:
        """Require every listed Organization to be ACTIVE and linked to this workspace.

        Args:
            None.
        Return:
            Validated multi-Organization project listing.
        """
        for entry in self.organizations:
            _require_workspace_link(
                workspace_id=self.workspace_id,
                organization=entry.organization,
                activity=entry.activity,
            )
        result = self
        return result


class OrganizationDeleteResponse(StrictSchemaModel):
    """Authoritative hard-delete receipt from DELETE /internal/v1/organizations/{id}."""

    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Target native Organization UUID."),
    ]
    deleted: Annotated[
        bool,
        Field(description="True when the Organization existed and was hard-deleted."),
    ]
    deleted_dag_run_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(
            alias="deletedDagRunIds",
            description="Bound DAG-run UUIDs hard-deleted alongside the Organization.",
        ),
    ]
    deleted_team_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(
            alias="deletedTeamIds",
            description="Team UUIDs hard-deleted alongside the Organization.",
        ),
    ]
