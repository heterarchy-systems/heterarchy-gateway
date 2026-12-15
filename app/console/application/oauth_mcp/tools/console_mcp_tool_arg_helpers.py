"""Shared strict argument parsers and profile helpers for Streamable HTTP MCP tools."""

import re
from uuid import UUID, uuid4

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.base_types import JsonObject, JsonValue

_SLUG_SEPARATOR_RE = re.compile(r"[^a-z0-9]+")
_MAX_STABLE_NAME_LEN = 64


def optional_canonical_uuid_argument(
    *,
    arguments: ToolArguments,
    name: str,
) -> UUID | None:
    """Read an optional canonical non-nil lowercase UUID tool argument.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Parsed canonical UUID when provided, or None when omitted or null.
    """
    raw = arguments.get(name)
    if raw is None:
        return None
    result = canonical_uuid_argument(arguments=arguments, name=name)
    return result


def resolved_uuid_argument(*, arguments: ToolArguments, name: str) -> UUID:
    """Read an optional canonical UUID argument or generate a fresh UUIDv4 when omitted.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Caller-supplied canonical UUID or newly generated UUIDv4.
    """
    existing = optional_canonical_uuid_argument(arguments=arguments, name=name)
    result = existing if existing is not None else uuid4()
    return result


def required_str_argument(*, arguments: ToolArguments, name: str) -> str:
    """Read one required string argument (empty string allowed when schema permits).

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Exact string value from arguments.
    """
    raw = arguments.get(name)
    if not isinstance(raw, str):
        raise ValueError(f"{name} must be a string")
    result = raw
    return result


def required_non_empty_str_argument(*, arguments: ToolArguments, name: str) -> str:
    """Read one required non-blank trimmed string argument.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Trimmed non-empty string.
    """
    raw = required_str_argument(arguments=arguments, name=name)
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"{name} must not be blank")
    result = cleaned
    return result


def optional_str_argument(*, arguments: ToolArguments, name: str) -> str | None:
    """Read one optional string argument while rejecting non-string JSON types.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Exact string value or None when omitted or null.
    """
    raw = arguments.get(name)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{name} must be a string or null")
    result = raw
    return result


def optional_trimmed_str_argument(*, arguments: ToolArguments, name: str) -> str | None:
    """Read an optional trimmed non-empty string argument, turning blank text into None.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Trimmed non-empty string, or None when omitted, null, or blank.
    """
    raw = optional_str_argument(arguments=arguments, name=name)
    if raw is None:
        return None
    cleaned = raw.strip()
    result = cleaned if cleaned else None
    return result


def required_positive_int_argument(*, arguments: ToolArguments, name: str) -> int:
    """Read one required positive strict integer (excluding booleans).

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        Positive integer >= 1.
    """
    raw = arguments.get(name)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"{name} must be a positive integer")
    result = raw
    return result


def optional_bounded_int_argument(
    *,
    arguments: ToolArguments,
    name: str,
    minimum: int,
    maximum: int,
    default: int,
) -> int:
    """Read an optional strict integer bounded within [minimum, maximum].

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
        minimum: Inclusive lower bound.
        maximum: Inclusive upper bound.
        default: Default integer when argument is omitted or null.
    Return:
        Bounded integer value.
    """
    raw = arguments.get(name)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or not minimum <= raw <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    result = raw
    return result


def optional_bool_argument(*, arguments: ToolArguments, name: str, default: bool) -> bool:
    """Read an optional strict boolean tool argument.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
        default: Fallback boolean when omitted or null.
    Return:
        Boolean argument value.
    """
    raw = arguments.get(name)
    if raw is None:
        return default
    if not isinstance(raw, bool):
        raise ValueError(f"{name} must be a boolean")
    result = raw
    return result


def optional_str_list_argument(*, arguments: ToolArguments, name: str) -> list[str]:
    """Read an optional JSON array of strings, defaulting to an empty list.

    Args:
        arguments: MCP tool arguments mapping.
        name: Argument key name.
    Return:
        List of validated string elements.
    """
    raw = arguments.get(name)
    if raw is None:
        empty: list[str] = []
        return empty
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"{name} must be an array of strings")
    result = [item for item in raw if isinstance(item, str)]
    return result


def slugify_profile_stable_name(*, display_name: str, fallback_request_id: UUID) -> str:
    """Derive a lowercase ASCII hyphenated stable_name from display_name.

    Args:
        display_name: Human-readable Agent Profile display name.
        fallback_request_id: Request UUID used for deterministic fallback when slug is empty.
    Return:
        Non-empty lowercase slug capped at 64 characters.
    """
    slug = _SLUG_SEPARATOR_RE.sub("-", display_name.strip().lower()).strip("-")
    bounded = slug[:_MAX_STABLE_NAME_LEN].rstrip("-")
    result = bounded if bounded else f"agent-{str(fallback_request_id)[:8]}"
    return result


def build_optional_execution_preference(
    *,
    arguments: ToolArguments,
    preferred_model: str | None,
    preferred_reasoning: str | None,
    base_capabilities: list[str],
) -> JsonObject | None:
    """Build an ExecutionPreferenceSchema wire object when cli_engine is supplied.

    Args:
        arguments: MCP tool arguments mapping containing optional cli_engine.
        preferred_model: Resolved preferred model identifier or None.
        preferred_reasoning: Resolved preferred reasoning level or None.
        base_capabilities: Capability labels copied into executionPreference.capabilities.
    Return:
        CamelCase executionPreference wire dictionary, or None when cli_engine is omitted.
    """
    raw_engine = optional_trimmed_str_argument(arguments=arguments, name="cli_engine")
    if raw_engine is None:
        return None
    engine = CliEngineEnum(raw_engine)
    if preferred_model is None:
        raise ValueError("cli_engine requires preferred_model to build executionPreference")
    capabilities: list[JsonValue] = list(base_capabilities)
    result: JsonObject = {
        "cliEngine": engine.value,
        "preferredModel": preferred_model,
        "preferredReasoning": preferred_reasoning,
        "capabilities": capabilities,
        "rolePromptDigestHex": None,
    }
    return result
