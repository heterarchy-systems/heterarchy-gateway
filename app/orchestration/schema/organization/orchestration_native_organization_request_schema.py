"""Strict request contracts for native Organization mutations (frozen slice-1 contract)."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from app.orchestration.application.inner_dto.organization.organization_native_inner_dto import (
    OrganizationCreateCommandDto,
    OrganizationTeamCreateCommandDto,
    OrganizationTeamMemberAddCommandDto,
    OrganizationTeamMemberInputDto,
    OrganizationTeamMemberRemoveCommandDto,
    OrganizationTeamRetireCommandDto,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    OrganizationDisplayName,
    OrganizationPurpose,
    OrganizationTeamMaxMembers,
    OrganizationTeamName,
    OrganizationTeamPurpose,
    OrganizationTeamRole,
    PositiveTeamRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import (
    OptionalPersonaSkillIdInput,
    fill_optional_wire_keys,
)

_MEMBER_OPTIONAL_WIRE_KEYS: tuple[tuple[str, JsonValue], ...] = (("personaSkillId", None),)


class OrganizationCreateRequest(StrictSchemaModel):
    """Create one native Organization with its single Orchestrator."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Caller-chosen fresh Organization UUID."),
    ]
    display_name: Annotated[
        OrganizationDisplayName,
        Field(alias="displayName", description="Single-line display name of 1..=128 chars."),
    ]
    purpose: Annotated[OrganizationPurpose, Field(description="Purpose of 0..=2048 chars.")]
    orchestrator_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="orchestratorProfileId",
            description="Existing global Agent Profile UUID serving as Orchestrator.",
        ),
    ]

    def to_inner_dto(self, *, workspace_id: UUID) -> OrganizationCreateCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            workspace_id: Workspace the Gateway resolved from the project; never client input.
        Return:
            Immutable Organization create command.
        """
        result = OrganizationCreateCommandDto(
            request_id=self.request_id,
            organization_id=self.organization_id,
            display_name=self.display_name,
            purpose=self.purpose,
            orchestrator_profile_id=self.orchestrator_profile_id,
            workspace_id=workspace_id,
        )
        return result


class OrganizationTeamMemberInputSchema(StrictSchemaModel):
    """One existing global Agent Profile selected as an initial Team member."""

    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Existing global Agent Profile UUID."),
    ]
    role: Annotated[
        OrganizationTeamRole | None,
        Field(description="Optional single-line free-text role label of 1..=64 chars."),
    ]
    persona_skill_id: Annotated[
        OptionalPersonaSkillIdInput,
        Field(
            alias="personaSkillId",
            description="Optional per-member Mission Persona skill ID override.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional personaSkillId is omitted.

        Args:
            value: Unvalidated Team member input JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_MEMBER_OPTIONAL_WIRE_KEYS)
        return result

    def to_inner_dto(self) -> OrganizationTeamMemberInputDto:
        """Convert the validated member selection into an immutable DTO.

        Args:
            None.
        Return:
            Immutable member selection.
        """
        result = OrganizationTeamMemberInputDto(
            profile_id=self.profile_id,
            role=self.role,
            persona_skill_id=self.persona_skill_id,
        )
        return result


class OrganizationTeamCreateRequest(StrictSchemaModel):
    """Form one native Organization Team from existing global Agent Profiles."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Caller-chosen fresh Team UUID."),
    ]
    name: Annotated[OrganizationTeamName, Field(description="Nonblank Team name.")]
    purpose: Annotated[OrganizationTeamPurpose, Field(description="Team purpose.")]
    max_members: Annotated[
        OrganizationTeamMaxMembers,
        Field(alias="maxMembers", description="Team member capacity (2..=8)."),
    ]
    members: Annotated[
        list[OrganizationTeamMemberInputSchema],
        Field(description="Initial Team members; caps are enforced by Orchestration."),
    ]

    def to_inner_dto(self) -> OrganizationTeamCreateCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Team create command.
        """
        result = OrganizationTeamCreateCommandDto(
            request_id=self.request_id,
            team_id=self.team_id,
            name=self.name,
            purpose=self.purpose,
            max_members=self.max_members,
            members=tuple(member.to_inner_dto() for member in self.members),
        )
        return result


class OrganizationTeamMemberAddRequest(StrictSchemaModel):
    """Add one existing global Agent Profile to an exact Team revision."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_team_revision: Annotated[
        PositiveTeamRevision,
        Field(alias="expectedTeamRevision", description="Expected current Team revision."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Existing global Agent Profile UUID."),
    ]
    role: Annotated[
        OrganizationTeamRole | None,
        Field(description="Optional single-line free-text role label of 1..=64 chars."),
    ]
    persona_skill_id: Annotated[
        OptionalPersonaSkillIdInput,
        Field(
            alias="personaSkillId",
            description="Optional per-member Mission Persona skill ID override.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional personaSkillId is omitted.

        Args:
            value: Unvalidated Team member add JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_MEMBER_OPTIONAL_WIRE_KEYS)
        return result

    def to_inner_dto(self) -> OrganizationTeamMemberAddCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable member add command.
        """
        result = OrganizationTeamMemberAddCommandDto(
            request_id=self.request_id,
            expected_team_revision=self.expected_team_revision,
            profile_id=self.profile_id,
            role=self.role,
            persona_skill_id=self.persona_skill_id,
        )
        return result


class OrganizationTeamMemberRemoveRequest(StrictSchemaModel):
    """Remove one joined member from an exact Team revision."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_team_revision: Annotated[
        PositiveTeamRevision,
        Field(alias="expectedTeamRevision", description="Expected current Team revision."),
    ]
    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Participation UUID of the member to remove."),
    ]

    def to_inner_dto(self) -> OrganizationTeamMemberRemoveCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable member remove command.
        """
        result = OrganizationTeamMemberRemoveCommandDto(
            request_id=self.request_id,
            expected_team_revision=self.expected_team_revision,
            participation_id=self.participation_id,
        )
        return result


class OrganizationTeamRetireRequest(StrictSchemaModel):
    """Retire one exact native Organization Team revision."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_team_revision: Annotated[
        PositiveTeamRevision,
        Field(alias="expectedTeamRevision", description="Expected current Team revision."),
    ]

    def to_inner_dto(self) -> OrganizationTeamRetireCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Team retire command.
        """
        result = OrganizationTeamRetireCommandDto(
            request_id=self.request_id,
            expected_team_revision=self.expected_team_revision,
        )
        return result


class OrganizationTeamDeleteRequest(StrictSchemaModel):
    """Permanently delete one native Organization Team and release its capacity slot."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_team_revision: Annotated[
        PositiveTeamRevision,
        Field(alias="expectedTeamRevision", description="Expected current Team revision."),
    ]

    def to_inner_dto(self) -> OrganizationTeamRetireCommandDto:
        """Convert the validated delete request into an immutable revision-checked command DTO.

        Args:
            None.
        Return:
            Immutable Team delete command payload.
        """
        result = OrganizationTeamRetireCommandDto(
            request_id=self.request_id,
            expected_team_revision=self.expected_team_revision,
        )
        return result
