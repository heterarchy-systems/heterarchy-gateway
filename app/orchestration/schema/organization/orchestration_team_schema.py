"""Strict request and response contracts for Orchestration Team and Membership routes."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveTeamRevision,
    TeamMembershipState,
    TeamState,
    UnsignedTeamRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import (
    OptionalPersonaSkillId,
    fill_optional_wire_keys,
)

_TEAM_MEMBER_RECORD_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (("personaSkillId", None),)


class TeamResponse(StrictSchemaModel):
    """One bounded Workspace Team summary returned by Orchestration."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Authoritative Team UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    name: Annotated[str, Field(description="Durable Team name.")]
    purpose: Annotated[str, Field(description="Durable Team purpose.")]
    state: Annotated[TeamState, Field(description="Closed durable Team lifecycle state.")]
    revision: Annotated[UnsignedTeamRevision, Field(description="Current Team revision.")]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Team creation time in Unix milliseconds."),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Team update time in Unix milliseconds."),
    ]
    formed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="formedAtMs", description="Optional Team formation time in Unix milliseconds."),
    ]


class TeamPageResponse(StrictSchemaModel):
    """Bounded Workspace Team page returned by Orchestration."""

    items: Annotated[list[TeamResponse], Field(description="Ordered Workspace Team summaries.")]
    truncated: Annotated[
        bool,
        Field(description="Whether additional Teams exist beyond the requested limit."),
    ]


class TeamMemberSummarySchema(StrictSchemaModel):
    """One bounded durable Team membership summary."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Workspace participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="profileId", description="Optional bound Agent Profile UUID."),
    ]
    role: Annotated[str | None, Field(description="Optional declared role inside the Team.")]
    state: Annotated[
        TeamMembershipState,
        Field(description="Closed Team membership lifecycle state."),
    ]
    revision: Annotated[UnsignedTeamRevision, Field(description="Exact membership revision.")]
    joined_at_ms: Annotated[
        TimestampMs,
        Field(alias="joinedAtMs", description="Membership join time in Unix milliseconds."),
    ]
    left_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="leftAtMs", description="Optional membership leave time in Unix milliseconds."),
    ]


class TeamMemberPageResponse(StrictSchemaModel):
    """Bounded Team membership page returned by Orchestration."""

    items: Annotated[
        list[TeamMemberSummarySchema],
        Field(description="Ordered Team membership summaries."),
    ]
    truncated: Annotated[
        bool,
        Field(description="Whether additional memberships exist beyond the requested limit."),
    ]


class TeamCreatorSchema(StrictSchemaModel):
    """Creator provenance persisted on an authoritative Team record."""

    key: Annotated[str, Field(description="Durable creator provenance key.")]
    display_name: Annotated[
        str,
        Field(alias="displayName", description="Creator display name recorded at creation."),
    ]
    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="participationId", description="Optional creator participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="profileId", description="Optional creator Agent Profile UUID."),
    ]
    participant_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="participantId", description="Optional creator participant UUID."),
    ]
    session_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="sessionId", description="Optional creator logical Session UUID."),
    ]


class TeamRecordSchema(StrictSchemaModel):
    """Complete authoritative Team record returned inside a Team mutation receipt."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Authoritative Team UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    name: Annotated[str, Field(description="Durable Team name.")]
    purpose: Annotated[str, Field(description="Durable Team purpose.")]
    state: Annotated[TeamState, Field(description="Closed durable Team lifecycle state.")]
    revision: Annotated[UnsignedTeamRevision, Field(description="Current Team revision.")]
    created_by: Annotated[
        TeamCreatorSchema,
        Field(alias="createdBy", description="Durable Team creator provenance."),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Team creation time in Unix milliseconds."),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Team update time in Unix milliseconds."),
    ]
    formed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="formedAtMs", description="Optional Team formation time in Unix milliseconds."),
    ]


class TeamMemberRecordSchema(StrictSchemaModel):
    """Complete durable Team membership record inside a Team mutation receipt."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Owning Team UUID."),
    ]
    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Workspace participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="profileId", description="Optional linked Agent Profile UUID."),
    ]
    display_name: Annotated[
        str | None,
        Field(alias="displayName", description="Optional Profile display name decoration."),
    ]
    role: Annotated[str | None, Field(description="Optional declared role inside the Team.")]
    persona_skill_id: Annotated[
        OptionalPersonaSkillId,
        Field(
            alias="personaSkillId",
            description="Resolved or overridden Mission Persona skill ID.",
        ),
    ]
    state: Annotated[
        TeamMembershipState,
        Field(description="Closed Team membership lifecycle state."),
    ]
    revision: Annotated[UnsignedTeamRevision, Field(description="Exact membership revision.")]
    joined_at_ms: Annotated[
        TimestampMs,
        Field(alias="joinedAtMs", description="Membership join time in Unix milliseconds."),
    ]
    left_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="leftAtMs", description="Optional membership leave time in Unix milliseconds."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional personaSkillId is omitted in Team member records.

        Args:
            value: Unvalidated Team member record JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_TEAM_MEMBER_RECORD_OPTIONAL_KEYS)
        return result


class TeamMutationReceiptSchema(StrictSchemaModel):
    """Immutable Operations Team mutation receipt."""

    team: Annotated[TeamRecordSchema, Field(description="Authoritative post-mutation Team record.")]
    membership: Annotated[
        TeamMemberRecordSchema | None,
        Field(description="Optional affected membership record."),
    ]
    initial_members: Annotated[
        list[TeamMemberRecordSchema],
        Field(alias="initialMembers", description="Frozen initial Team roster when created."),
    ]
    created: Annotated[bool, Field(description="Whether this command inserted a new record.")]
    replayed: Annotated[bool, Field(description="Whether this command replayed a prior receipt.")]


class TeamRetireRequest(StrictSchemaModel):
    """Operator-authorized request to retire one exact Team revision."""

    scope: Annotated[
        WorkspaceQueryScopeSchema,
        Field(description="Forge/Workspace scope fence for this Team mutation."),
    ]
    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Target Team UUID matching the path."),
    ]
    expected_team_revision: Annotated[
        PositiveTeamRevision,
        Field(
            alias="expectedTeamRevision",
            description="Expected current Team revision for CAS protection.",
        ),
    ]


class TeamMutationResponse(StrictSchemaModel):
    """Complete source-fenced Team mutation envelope returned by Orchestration."""

    scope: Annotated[
        WorkspaceQueryScopeSchema,
        Field(description="Echoed Forge/Workspace scope fence."),
    ]
    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Echoed idempotency request UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Echoed Team UUID."),
    ]
    mutation: Annotated[
        TeamMutationReceiptSchema,
        Field(description="Immutable Operations receipt for the Team mutation."),
    ]
