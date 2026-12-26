"""Strict schemas for Console Organization Blueprint Presets (CEO + Teams) persisted in PostgreSQL."""

from typing import Annotated

from pydantic import Field, field_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.hub.console_team_preset_schema import (
    TeamPresetMemberSpec,
    normalize_team_preset_id,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import (
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)


class OrganizationPresetTeamSpec(StrictSchemaModel):
    """Declarative Team blueprint inside a reusable Organization Preset."""

    team_name: Annotated[
        str,
        Field(description="Durable Team display name.", min_length=1, max_length=128),
    ]
    purpose: Annotated[
        str,
        Field(description="Team mission / charter description.", max_length=2048),
    ]
    members: Annotated[
        list[TeamPresetMemberSpec],
        Field(
            description="Ordered Team member specifications (2..=8 seats).",
            min_length=2,
            max_length=8,
        ),
    ]

    @field_validator("team_name")
    @classmethod
    def validate_team_name(cls, value: str) -> str:
        """Trim and reject control characters on team_name.

        Args:
            value: Raw team display name.
        Return:
            Trimmed single-line team name.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="team_name")
        result = reject_control_chars(value=cleaned, allow_newlines=False, label="team_name")
        return result

    @field_validator("purpose")
    @classmethod
    def validate_purpose(cls, value: str) -> str:
        """Trim and reject disallowed control characters in team purpose.

        Args:
            value: Raw team purpose text.
        Return:
            Cleaned purpose text.
        """
        result = reject_control_chars(value=value.strip(), allow_newlines=True, label="purpose")
        return result


class OrganizationPresetItem(StrictSchemaModel):
    """Persisted Organization Blueprint Preset including CEO Orchestrator and Teams."""

    preset_id: Annotated[
        str,
        Field(
            description="Stable organization preset slug identifier.", min_length=1, max_length=80
        ),
    ]
    display_name: Annotated[
        str,
        Field(
            description="Human-readable Organization preset title.", min_length=1, max_length=128
        ),
    ]
    description: Annotated[
        str,
        Field(description="Preset summary description.", max_length=2048),
    ]
    organization_purpose: Annotated[
        str,
        Field(
            description="Default Organization purpose applied when provisioning.", max_length=2048
        ),
    ]
    orchestrator: Annotated[
        TeamPresetMemberSpec,
        Field(description="CEO Orchestrator profile specification."),
    ]
    teams: Annotated[
        list[OrganizationPresetTeamSpec],
        Field(
            description="Ordered Teams included in this Organization blueprint (1..=4 teams).",
            min_length=1,
            max_length=4,
        ),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Last update epoch milliseconds.", ge=0),
    ]


class OrganizationPresetsResponse(StrictSchemaModel):
    """Inventory of PostgreSQL-persisted Organization Blueprint Presets."""

    presets: Annotated[
        list[OrganizationPresetItem],
        Field(description="Persisted Organization Presets ordered by most recently updated."),
    ]


class UpsertOrganizationPresetRequest(ConsoleInputModel):
    """Create or update a declarative Organization Blueprint Preset."""

    preset_id: Annotated[
        str,
        Field(description="Preset slug identifier.", min_length=1, max_length=80),
    ]
    display_name: Annotated[
        str,
        Field(description="Organization preset title.", min_length=1, max_length=128),
    ]
    description: Annotated[
        str,
        Field(description="Preset summary description.", max_length=2048),
    ] = ""
    organization_purpose: Annotated[
        str,
        Field(description="Organization purpose text applied on deployment.", max_length=2048),
    ] = ""
    orchestrator: Annotated[
        TeamPresetMemberSpec,
        Field(description="CEO Orchestrator profile specification."),
    ]
    teams: Annotated[
        list[OrganizationPresetTeamSpec],
        Field(description="Ordered Teams to deploy (1..=4 teams).", min_length=1, max_length=4),
    ]

    @field_validator("preset_id")
    @classmethod
    def validate_preset_id(cls, value: str) -> str:
        """Normalize and validate preset_id slug.

        Args:
            value: Raw preset slug.
        Return:
            Normalized lowercase preset slug.
        """
        result = normalize_team_preset_id(raw_id=value)
        return result

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        """Trim and reject control characters on display_name.

        Args:
            value: Raw preset display name.
        Return:
            Trimmed single-line display name.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="display_name")
        result = reject_control_chars(value=cleaned, allow_newlines=False, label="display_name")
        return result

    @field_validator("description", "organization_purpose")
    @classmethod
    def validate_multiline_text(cls, value: str) -> str:
        """Trim and reject disallowed control characters while preserving newlines.

        Args:
            value: Raw description or organization_purpose text.
        Return:
            Cleaned multiline text.
        """
        result = reject_control_chars(value=value.strip(), allow_newlines=True, label="preset text")
        return result


class ApplyOrganizationPresetRequest(ConsoleInputModel):
    """Provision or reconfigure an Organization (CEO + Teams) from a saved Organization Preset."""

    workspace_id: Annotated[
        str,
        Field(description="Target canonical workspace UUID.", min_length=1, max_length=128),
    ]
    organization_id: Annotated[
        str | None,
        Field(
            description="Optional target existing Organization UUID inside workspace_id.",
            max_length=128,
        ),
    ] = None
    create_new: Annotated[
        bool,
        Field(
            description=(
                "When True, create a brand-new Organization in workspace_id alongside existing ones."
            )
        ),
    ] = False
    organization_name: Annotated[
        str | None,
        Field(description="Optional Organization display name override.", max_length=128),
    ] = None
    replace_existing_teams: Annotated[
        bool,
        Field(description="When True, delete existing active teams before creating preset teams."),
    ] = True
    reuse_idle_profiles: Annotated[
        bool,
        Field(
            description="When True, reuse matching unassigned active Agent Profiles before creating."
        ),
    ] = True

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, value: str) -> str:
        """Require a canonical non-nil workspace UUID.

        Args:
            value: Raw workspace UUID string.
        Return:
            Canonical lowercase hyphenated UUID string.
        """
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=value.strip()))
        result = str(parsed)
        return result

    @field_validator("organization_id")
    @classmethod
    def validate_optional_organization_id(cls, value: str | None) -> str | None:
        """Require a canonical non-nil Organization UUID when explicitly provided.

        Args:
            value: Optional raw Organization UUID string.
        Return:
            Canonical lowercase hyphenated UUID string or None.
        """
        if value is None or not value.strip():
            return None
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=value.strip()))
        result = str(parsed)
        return result

    @field_validator("organization_name")
    @classmethod
    def validate_optional_org_name(cls, value: str | None) -> str | None:
        """Normalize optional organization_name override.

        Args:
            value: Optional raw Organization name.
        Return:
            Trimmed single-line Organization name or None.
        """
        if value is None or not value.strip():
            return None
        result = reject_control_chars(
            value=value.strip(), allow_newlines=False, label="organization_name"
        )
        return result


class ApplyOrganizationPresetResponse(StrictSchemaModel):
    """Receipt returned after deploying an Organization Preset (CEO + Teams) into a workspace."""

    preset_id: Annotated[str, Field(description="Applied Organization Preset identifier slug.")]
    organization_id: Annotated[str, Field(description="Created or updated Organization UUID.")]
    orchestrator_profile_id: Annotated[
        str, Field(description="CEO Orchestrator Agent Profile UUID.")
    ]
    created_team_ids: Annotated[
        list[str],
        Field(description="Newly created Organization Team UUIDs."),
    ]
    created_profile_ids: Annotated[
        list[str],
        Field(description="Newly provisioned Agent Profile UUIDs."),
    ]
    reused_profile_ids: Annotated[
        list[str],
        Field(description="Reused existing Agent Profile UUIDs."),
    ]
