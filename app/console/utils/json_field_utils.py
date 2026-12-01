"""Lenient None-returning extractors for untrusted or semi-structured JsonValue fields."""

from collections.abc import Sequence

from app.shared.types.base_types import JsonObject, JsonValue


def as_json_object(value: JsonValue) -> JsonObject | None:
    """Return ``value`` as a typed JSON object mapping when it is a dict, else None.

    Args:
        value: Arbitrary decoded JSON value.
    Return:
        Dictionary mapping string keys to JSON values, or None.
    """
    if not isinstance(value, dict):
        empty: JsonObject | None = None
        return empty
    result: JsonObject = value
    return result


def as_json_array(value: JsonValue) -> list[JsonValue] | None:
    """Return ``value`` as a typed JSON array list when it is a list, else None.

    Args:
        value: Arbitrary decoded JSON value.
    Return:
        List of JSON values, or None.
    """
    if not isinstance(value, list):
        empty: list[JsonValue] | None = None
        return empty
    result: list[JsonValue] = value
    return result


def optional_non_empty_str(value: JsonValue) -> str | None:
    """Return a trimmed non-empty string, or None for non-string or blank values.

    Args:
        value: Arbitrary decoded JSON value.
    Return:
        Trimmed non-empty string, or None.
    """
    if not isinstance(value, str):
        empty: str | None = None
        return empty
    cleaned = value.strip()
    result = cleaned if cleaned else None
    return result


def first_non_empty_str(values: Sequence[JsonValue]) -> str | None:
    """Return the first trimmed non-empty string from ordered JSON candidate values.

    Args:
        values: Ordered candidate JSON values to inspect.
    Return:
        First trimmed non-empty string found, or None when none qualify.
    """
    for candidate in values:
        cleaned = optional_non_empty_str(value=candidate)
        if cleaned is not None:
            return cleaned
    result: str | None = None
    return result


def bounded_optional_str(value: JsonValue, *, limit: int) -> str | None:
    """Extract an optional non-empty string truncated to at most ``limit`` characters.

    Args:
        value: Arbitrary decoded JSON value.
        limit: Maximum retained character count (non-negative).
    Return:
        Truncated non-empty string, or None.
    """
    if limit < 0:
        raise ValueError("limit must be non-negative")
    cleaned = optional_non_empty_str(value=value)
    result = cleaned[:limit] if cleaned is not None else None
    return result


def optional_strict_int(value: JsonValue) -> int | None:
    """Return an integer when ``value`` is a strict ``int`` (excluding ``bool``), else None.

    Args:
        value: Arbitrary decoded JSON value.
    Return:
        Exact integer value, or None.
    """
    result: int | None = value if isinstance(value, int) and not isinstance(value, bool) else None
    return result


def optional_strict_int_or_str(value: JsonValue) -> int | str | None:
    """Return ``value`` when it is a strict ``int`` (non-bool) or ``str``, else None.

    Args:
        value: Arbitrary decoded JSON value.
    Return:
        Integer or string scalar, or None.
    """
    result: int | str | None = (
        value if isinstance(value, (int, str)) and not isinstance(value, bool) else None
    )
    return result
