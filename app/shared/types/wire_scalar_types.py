"""Parse JSON UUID, integer, string, and enum scalars while retaining strict model policies."""

import re
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field, JsonValue, TypeAdapter

_UUID_ADAPTER = TypeAdapter(UUID)
_PERSONA_SKILL_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

INT32_MIN = -(2**31)
INT32_MAX = 2**31 - 1
INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
UINT8_MAX = 255
UINT32_MAX = 2**32 - 1
UINT64_MAX = 2**64 - 1


def parse_wire_uuid(value: UUID | JsonValue) -> UUID:
    """Parse a UUID string at a JSON boundary or retain an already typed UUID.

    Args:
        value: A UUID instance or a JSON scalar supplied by the caller.
    Return:
        A parsed UUID with all UUID versions and the nil identity preserved.
    """
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise ValueError("UUID fields require a UUID string")
    result = _UUID_ADAPTER.validate_python(value)
    return result


def require_non_nil_uuid(value: UUID) -> UUID:
    """Reject the nil UUID after parsing a typed wire UUID.

    Args:
        value: Parsed UUID value.
    Return:
        Validated non-nil UUID.
    """
    if value.int == 0:
        raise ValueError("UUID field must be a non-nil UUID")
    result = value
    return result


def parse_wire_enum[EnumT: StrEnum](
    enum_type: type[EnumT],
    value: EnumT | JsonValue,
) -> EnumT:
    """Parse a declared string enum without coercing other JSON primitive types.

    Args:
        enum_type: Concrete vocabulary owned by the relevant feature.
        value: A string enum member or a JSON value supplied by the caller.
    Return:
        The member matching the exact declared wire value.
    """
    if not isinstance(value, str):
        raise ValueError("Enum fields require a declared string value")
    result = enum_type(value)
    return result


def require_non_blank_str(value: str, *, label: str = "String field") -> str:
    """Reject empty or whitespace-only strings without modifying the input text.

    Args:
        value: Input string to validate.
        label: Field label included in validation errors.
    Return:
        Original non-blank string.
    """
    if not value.strip():
        raise ValueError(f"{label} must not be blank")
    result = value
    return result


def reject_control_chars(
    value: str,
    *,
    allow_newlines: bool = False,
    label: str = "String field",
) -> str:
    """Reject NUL bytes and optionally CR/LF line-break characters.

    Args:
        value: Input string to validate.
        allow_newlines: Allow CR/LF characters when true; reject only NUL bytes.
        label: Field label included in validation errors.
    Return:
        Original validated string.
    """
    forbidden = ("\x00",) if allow_newlines else ("\x00", "\n", "\r")
    if any(char in value for char in forbidden):
        raise ValueError(f"{label} must not contain control characters")
    result = value
    return result


def require_clean_absolute_path(value: str, *, label: str = "Path") -> str:
    """Validate a trimmed non-empty absolute filesystem path without control characters.

    Args:
        value: Raw path string supplied by caller or configuration.
        label: Field label included in validation errors.
    Return:
        Trimmed validated absolute path string.
    """
    cleaned = reject_control_chars(value=value.strip(), allow_newlines=False, label=label)
    if not cleaned or not Path(cleaned).is_absolute():
        raise ValueError(f"{label} must be a clean absolute path")
    result = cleaned
    return result


def fill_optional_wire_keys(
    *,
    value: JsonValue,
    defaults: tuple[tuple[str, JsonValue], ...],
) -> JsonValue:
    """Populate explicit defaults for omitted optional wire keys before strict validation.

    Args:
        value: Unvalidated JSON value received at a strict schema boundary.
        defaults: Ordered ``(wire_key, fallback_value)`` pairs to backfill when absent.
    Return:
        Shallow-copied JSON object with explicit fallback entries, or unchanged value.
    """
    if not isinstance(value, dict):
        return value
    normalized = dict(value)
    for key, fallback in defaults:
        if key not in normalized:
            normalized[key] = fallback
    result: JsonValue = normalized
    return result


def _validate_non_null_persona_skill_id(
    value: str,
    *,
    allow_blank_as_none: bool,
) -> str | None:
    """Validate a non-null Mission Persona skill identifier against the frozen slug grammar.

    Args:
        value: Candidate skill identifier string.
        allow_blank_as_none: Normalize empty or whitespace-only strings to None when True.
    Return:
        Validated skill identifier string, or None when normalized from blank text.
    """
    if allow_blank_as_none and not value.strip():
        return None
    if _PERSONA_SKILL_ID_PATTERN.fullmatch(value) is None:
        raise ValueError("personaSkillId must match ^[a-z0-9][a-z0-9-]{0,63}$")
    result = value
    return result


def normalize_optional_persona_skill_id(value: JsonValue) -> str | None:
    """Normalize an optional request personaSkillId (blank -> None, non-blank -> strict slug).

    Args:
        value: Incoming JSON scalar or None.
    Return:
        Validated persona skill identifier or None.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("personaSkillId must be a string or null")
    result = _validate_non_null_persona_skill_id(value=value, allow_blank_as_none=True)
    return result


def parse_optional_persona_skill_id(value: JsonValue) -> str | None:
    """Parse an optional response personaSkillId strictly (rejecting blank or invalid strings).

    Args:
        value: Source JSON scalar or None.
    Return:
        Validated persona skill identifier or None.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("personaSkillId must be a string or null")
    result = _validate_non_null_persona_skill_id(value=value, allow_blank_as_none=False)
    return result


type WireUUID = Annotated[UUID, BeforeValidator(parse_wire_uuid)]
type NonNilWireUUID = Annotated[WireUUID, AfterValidator(require_non_nil_uuid)]
type OptionalPersonaSkillIdInput = Annotated[
    str | None,
    BeforeValidator(normalize_optional_persona_skill_id),
]
type OptionalPersonaSkillId = Annotated[
    str | None,
    BeforeValidator(parse_optional_persona_skill_id),
]
type UInt8 = Annotated[int, Field(ge=0, le=UINT8_MAX)]
type Int64 = Annotated[int, Field(ge=INT64_MIN, le=INT64_MAX)]
type UInt32 = Annotated[int, Field(ge=0, le=UINT32_MAX)]
type UInt64 = Annotated[int, Field(ge=0, le=UINT64_MAX)]
