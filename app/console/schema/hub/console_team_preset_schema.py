"""Strict schemas for Console Team Profile Presets persisted in PostgreSQL."""

import re
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationTeamMutationResponse,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.wire_scalar_types import (
    OptionalPersonaSkillIdInput,
    fill_optional_wire_keys,
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)
from app.shared.utils.model_policy import require_active_model

_PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
_ALLOWED_CLI_ENGINES: tuple[str, ...] = tuple(item.value for item in CliEngineEnum)
_MEMBER_OPTIONAL_DEFAULTS: tuple[tuple[str, JsonValue], ...] = (
    ("persona_skill_id", None),
    ("base_capabilities", []),
)


def normalize_team_preset_id(*, raw_id: str) -> str:
    """Normalize and validate a Team Preset slug identifier.

    Args:
        raw_id: Raw preset identifier provided by a user or tool caller.
    Return:
        Canonical lowercase preset slug matching ``^[a-z0-9][a-z0-9_-]{0,79}$``.
    Raises:
        ValueError: Normalized slug is empty or contains disallowed characters.
    """
    cleaned = raw_id.strip().lstrip("$").lstrip("/").replace(" ", "-").lower()
    cleaned = reject_control_chars(value=cleaned, allow_newlines=False, label="preset_id")
    if not _PRESET_ID_RE.fullmatch(cleaned):
        raise ValueError(
            "preset_id must start with a lowercase letter or digit and contain only "
            "lowercase letters, digits, hyphens, or underscores (1..=80 chars)"
        )
    return cleaned


def _normalize_capability_tag(*, raw_tag: str) -> str:
    """Validate and trim one non-empty capability label.

    Args:
        raw_tag: Raw capability tag string.
    Return:
        Cleaned capability label (1..=64 chars).
    Raises:
        ValueError: Tag exceeds 64 chars or contains control characters.
    """
    checked = reject_control_chars(
        value=raw_tag.strip(),
        allow_newlines=False,
        label="base_capabilities[]",
    )
    if len(checked) > 64:
        raise ValueError("base_capabilities[] entries must be <= 64 characters")
    return checked


class TeamPresetMemberSpec(StrictSchemaModel):
    """Declarative member slot specification inside a reusable Team Profile Preset."""

    display_name: Annotated[
        str,
        Field(
            description="Agent Profile display name for this team seat.",
            min_length=1,
            max_length=128,
        ),
    ]
    role_label: Annotated[
        str,
        Field(description="Single-line role label inside the Team.", min_length=1, max_length=64),
    ]
    cli_engine: Annotated[
        str,
        Field(
            description="CLI execution engine: claude, agy, or codex.", min_length=1, max_length=16
        ),
    ]
    model_id: Annotated[
        str,
        Field(description="Active model identifier for this seat.", min_length=1, max_length=128),
    ]
    reasoning_effort: Annotated[
        str,
        Field(
            description="Configured reasoning effort / effect tier.", min_length=1, max_length=32
        ),
    ]
    persona_skill_id: Annotated[
        OptionalPersonaSkillIdInput,
        Field(
            description="Optional bound Mission Persona skill ID (e.g. persona-geopolitics-analyst)."
        ),
    ]
    base_capabilities: Annotated[
        list[str],
        Field(description="Optional capability tags.", max_length=16),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_member_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults when optional member fields are omitted.

        Args:
            value: Raw member specification payload.
        Return:
            Normalized payload with persona_skill_id and base_capabilities populated.
        """
        result = fill_optional_wire_keys(value=value, defaults=_MEMBER_OPTIONAL_DEFAULTS)
        return result

    @field_validator("display_name", "role_label", "reasoning_effort")
    @classmethod
    def validate_single_line_text(cls, value: str) -> str:
        """Trim and reject control characters on single-line text fields.

        Args:
            value: Raw single-line string value.
        Return:
            Trimmed single-line string free of control characters.
        Raises:
            ValueError: Value is blank or contains control characters.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="team preset field")
        result = reject_control_chars(
            value=cleaned, allow_newlines=False, label="team preset field"
        )
        return result

    @field_validator("cli_engine")
    @classmethod
    def validate_cli_engine(cls, value: str) -> str:
        """Ensure cli_engine is one of the supported CLI execution engines.

        Args:
            value: Raw CLI engine identifier.
        Return:
            Normalized lowercase CLI engine token.
        Raises:
            ValueError: Engine is not in claude, agy, or codex.
        """
        normalized = value.strip().lower()
        if normalized not in _ALLOWED_CLI_ENGINES:
            allowed = ", ".join(sorted(_ALLOWED_CLI_ENGINES))
            raise ValueError(f"cli_engine must be one of: {allowed}")
        return normalized

    @field_validator("model_id")
    @classmethod
    def validate_model_id(cls, value: str) -> str:
        """Ensure model_id is a non-retired active model token.

        Args:
            value: Raw model identifier.
        Return:
            Trimmed active model identifier.
        Raises:
            ValueError: Model is blank, contains control characters, or is retired.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="model_id")
        checked = reject_control_chars(value=cleaned, allow_newlines=False, label="model_id")
        require_active_model(model=checked, label="model_id")
        return checked

    @field_validator("base_capabilities")
    @classmethod
    def validate_capabilities(cls, value: list[str]) -> list[str]:
        """Normalize and deduplicate capability tags.

        Args:
            value: Raw list of capability strings.
        Return:
            Deduplicated non-empty capability labels.
        Raises:
            ValueError: A capability tag exceeds 64 chars or contains control characters.
        """
        cleaned_tags = [_normalize_capability_tag(raw_tag=raw) for raw in value if raw.strip()]
        result = list(dict.fromkeys(cleaned_tags))
        return result


class TeamPresetItem(StrictSchemaModel):
    """Persisted Team Profile Preset for rapid Organization Team deployment."""

    preset_id: Annotated[
        str,
        Field(description="Stable preset slug identifier.", min_length=1, max_length=80),
    ]
    display_name: Annotated[
        str,
        Field(description="Default Team name and preset title.", min_length=1, max_length=128),
    ]
    description: Annotated[
        str,
        Field(description="Team purpose / charter text.", max_length=2048),
    ]
    members: Annotated[
        list[TeamPresetMemberSpec],
        Field(
            description="Ordered Team member specifications (2..=8 seats).",
            min_length=2,
            max_length=8,
        ),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Last update epoch milliseconds.", ge=0),
    ]


class TeamPresetsResponse(StrictSchemaModel):
    """Inventory of PostgreSQL-persisted Team Profile Presets."""

    presets: Annotated[
        list[TeamPresetItem],
        Field(description="Persisted Team Profile Presets ordered by most recently updated."),
    ]


class UpsertTeamPresetRequest(ConsoleInputModel):
    """Create or update a declarative Team Profile Preset."""

    preset_id: Annotated[
        str,
        Field(description="Preset slug identifier.", min_length=1, max_length=80),
    ]
    display_name: Annotated[
        str,
        Field(description="Default Team name and preset title.", min_length=1, max_length=128),
    ]
    description: Annotated[
        str,
        Field(description="Team purpose / charter text.", max_length=2048),
    ] = ""
    members: Annotated[
        list[TeamPresetMemberSpec],
        Field(
            description="Ordered Team member specifications (2..=8 seats).",
            min_length=2,
            max_length=8,
        ),
    ]

    @field_validator("preset_id")
    @classmethod
    def validate_preset_id(cls, value: str) -> str:
        """Normalize and validate preset_id slug.

        Args:
            value: Raw preset slug.
        Return:
            Normalized preset slug.
        """
        result = normalize_team_preset_id(raw_id=value)
        return result

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        """Trim and reject control characters on preset display_name.

        Args:
            value: Raw display name.
        Return:
            Trimmed single-line display name.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="display_name")
        result = reject_control_chars(value=cleaned, allow_newlines=False, label="display_name")
        return result

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        """Trim and reject NUL/control characters in description while allowing newlines.

        Args:
            value: Raw team charter description.
        Return:
            Cleaned description text.
        """
        result = reject_control_chars(value=value.strip(), allow_newlines=True, label="description")
        return result


class ApplyTeamPresetRequest(ConsoleInputModel):
    """Deploy a saved Team Profile Preset into an active Native Organization."""

    organization_id: Annotated[
        str,
        Field(description="Target Native Organization UUID.", min_length=1, max_length=128),
    ]
    team_name: Annotated[
        str | None,
        Field(
            description="Optional Team name override (defaults to preset display_name).",
            max_length=128,
        ),
    ] = None
    purpose: Annotated[
        str | None,
        Field(
            description="Optional Team purpose override (defaults to preset description).",
            max_length=2048,
        ),
    ] = None
    reuse_idle_profiles: Annotated[
        bool,
        Field(
            description="Reuse unassigned matching active Agent Profiles before creating new ones."
        ),
    ] = True

    @field_validator("organization_id")
    @classmethod
    def validate_organization_id(cls, value: str) -> str:
        """Require a canonical non-nil Organization UUID.

        Args:
            value: Raw Organization UUID string.
        Return:
            Canonical lowercase hyphenated UUID string.
        """
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=value.strip()))
        result = str(parsed)
        return result

    @field_validator("team_name")
    @classmethod
    def validate_optional_team_name(cls, value: str | None) -> str | None:
        """Normalize optional team_name override.

        Args:
            value: Optional raw Team name.
        Return:
            Trimmed single-line Team name or None.
        """
        if value is None or not value.strip():
            return None
        result = reject_control_chars(value=value.strip(), allow_newlines=False, label="team_name")
        return result

    @field_validator("purpose")
    @classmethod
    def validate_optional_purpose(cls, value: str | None) -> str | None:
        """Normalize optional purpose override.

        Args:
            value: Optional raw Team purpose.
        Return:
            Cleaned purpose text or None.
        """
        if value is None:
            return None
        result = reject_control_chars(value=value.strip(), allow_newlines=True, label="purpose")
        return result


class ApplyTeamPresetResponse(StrictSchemaModel):
    """Receipt returned after deploying a Team Profile Preset into an Organization."""

    preset: Annotated[TeamPresetItem, Field(description="Applied Team Profile Preset snapshot.")]
    team_mutation: Annotated[
        OrganizationTeamMutationResponse,
        Field(description="Authoritative Organization Team creation receipt."),
    ]
    reused_profile_ids: Annotated[
        list[str],
        Field(description="Existing idle Agent Profile UUIDs bound into this Team."),
    ]
    created_profile_ids: Annotated[
        list[str],
        Field(description="Newly provisioned Agent Profile UUIDs bound into this Team."),
    ]
