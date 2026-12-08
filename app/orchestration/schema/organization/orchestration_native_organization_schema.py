"""Strict response contracts for native Organization routes (frozen slice-1 contract)."""

from typing import Annotated, Self

from pydantic import Field, model_validator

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
    OrganizationTeamLeadershipStateEnum,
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


class OrganizationCapacitySchema(StrictSchemaModel):
    """Hard-cap usage of one native Organization (OrganizationCapacityWire)."""

    teams_used: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="teamsUsed", description="Teams counted against the cap, retired included."),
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
        Field(description="Organization Teams, retired included."),
    ]


class OrganizationTeamMutationResponse(StrictSchemaModel):
    """Native Organization Team mutation result or idempotent replay."""

    team: Annotated[OrganizationTeamSchema, Field(description="Post-mutation Team.")]
    capacity: Annotated[
        OrganizationCapacitySchema,
        Field(description="Post-mutation Organization capacity usage."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]
