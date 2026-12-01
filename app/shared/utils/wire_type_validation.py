"""Strict fail-closed wire payload validators shared across BFF feature modules."""

from collections.abc import Callable
from uuid import UUID

from pydantic import JsonValue

from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import (
    INT64_MAX,
    INT64_MIN,
    UINT8_MAX,
    UINT32_MAX,
    UINT64_MAX,
    parse_wire_uuid,
)


def _validate_wire_keys(
    *,
    payload: JsonObject,
    required_keys: tuple[str, ...],
    optional_keys: tuple[str, ...],
    label: str,
) -> None:
    """Validate that a JSON object has all required keys and no unknown keys.

    Args:
        payload: Decoded wire JSON object mapping.
        required_keys: Keys that the wire contract requires.
        optional_keys: Keys that may be omitted when null.
        label: Payload label included in validation errors.
    Return:
        None when all wire keys conform to the declared schema.
    """
    allowed_keys = (*required_keys, *optional_keys)
    if any(key not in payload for key in required_keys):
        raise ValueError(f"{label} is missing a required wire key")
    if any(key not in allowed_keys for key in payload):
        raise ValueError(f"{label} contains an unknown wire key")


def require_wire_object(
    payload: JsonValue,
    required_keys: tuple[str, ...],
    optional_keys: tuple[str, ...] = (),
    *,
    label: str = "Wire payload",
) -> JsonObject:
    """Require one JSON object carrying only the declared required and optional wire keys.

    Args:
        payload: Decoded JSON value returned by an upstream service.
        required_keys: Keys that the wire contract requires.
        optional_keys: Keys that the source may omit while serializing None.
        label: Payload label included in strict validation errors.
    Return:
        Validated JSON object retaining its decoded values.
    """
    if not isinstance(payload, dict):
        raise ValueError(f"{label} must be a JSON object")
    _validate_wire_keys(
        payload=payload,
        required_keys=required_keys,
        optional_keys=optional_keys,
        label=label,
    )
    result: JsonObject = payload
    return result


def normalize_omitted_wire_fields(payload: JsonValue, field_names: tuple[str, ...]) -> JsonValue:
    """Copy a JSON object and populate missing listed optional keys with explicit None.

    Args:
        payload: Decoded upstream JSON value.
        field_names: Declared wire field names that may be omitted when null.
    Return:
        Shallow dict copy with missing fields set to None, or payload unchanged.
    """
    if not isinstance(payload, dict):
        result = payload
        return result
    normalized: JsonObject = dict(payload)
    for field_name in field_names:
        normalized.setdefault(field_name, None)
    result = normalized
    return result


def wire_optional[ValueT](
    value: JsonValue | None,
    parser: Callable[[JsonValue], ValueT],
) -> ValueT | None:
    """Parse a nullable or omitted wire value with a strict parser.

    Args:
        value: Decoded JSON value, None literal, or absent field value.
        parser: Strict parser invoked when the value is non-null.
    Return:
        Parsed typed value or None.
    """
    result = None if value is None else parser(value)
    return result


def parse_wire_str(value: JsonValue, *, label: str = "Wire field") -> str:
    """Parse one strict wire string without coercing other primitives.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Exact decoded string.
    """
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    result = value
    return result


def parse_wire_bool(value: JsonValue, *, label: str = "Wire field") -> bool:
    """Parse one strict wire boolean without integer coercion.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Exact decoded boolean.
    """
    if type(value) is not bool:
        raise ValueError(f"{label} must be a boolean")
    result = value
    return result


def parse_wire_int(
    value: JsonValue,
    *,
    minimum: int = INT64_MIN,
    maximum: int = INT64_MAX,
    label: str = "Wire field",
) -> int:
    """Parse one strict wire integer inside explicit inclusive bounds.

    Args:
        value: Decoded JSON field value.
        minimum: Inclusive lower integer bound.
        maximum: Inclusive upper integer bound.
        label: Field label included in validation errors.
    Return:
        Validated exact integer.
    """
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer within [{minimum}, {maximum}]")
    result = value
    return result


def parse_wire_uint8(value: JsonValue, *, label: str = "Wire field") -> int:
    """Parse one strict unsigned 8-bit wire integer.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Validated integer within [0, 255].
    """
    result = parse_wire_int(value=value, minimum=0, maximum=UINT8_MAX, label=label)
    return result


def parse_wire_uint32(value: JsonValue, *, label: str = "Wire field") -> int:
    """Parse one strict unsigned 32-bit wire integer.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Validated integer within [0, 2**32 - 1].
    """
    result = parse_wire_int(value=value, minimum=0, maximum=UINT32_MAX, label=label)
    return result


def parse_wire_uint64(value: JsonValue, *, label: str = "Wire field") -> int:
    """Parse one strict unsigned 64-bit wire integer.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Validated integer within [0, 2**64 - 1].
    """
    result = parse_wire_int(value=value, minimum=0, maximum=UINT64_MAX, label=label)
    return result


def parse_wire_array(value: JsonValue, *, label: str = "Wire field") -> list[JsonValue]:
    """Parse one strict JSON array preserving original item order.

    Args:
        value: Decoded JSON field value.
        label: Field label included in validation errors.
    Return:
        Decoded JSON element list.
    """
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")
    result: list[JsonValue] = value
    return result


def parse_wire_str_tuple(
    value: JsonValue,
    *,
    label: str = "Wire field",
) -> tuple[str, ...]:
    """Parse a strict tuple of wire strings without coercing elements.

    Args:
        value: Decoded JSON array value.
        label: Field label included in validation errors.
    Return:
        Immutable tuple of exact wire strings.
    """
    items = parse_wire_array(value=value, label=label)
    result = tuple(parse_wire_str(value=item, label=label) for item in items)
    return result


def parse_wire_uuid_tuple(
    value: JsonValue,
    *,
    label: str = "Wire field",
) -> tuple[UUID, ...]:
    """Parse a strict tuple of wire UUID strings.

    Args:
        value: Decoded JSON array value.
        label: Field label included in validation errors.
    Return:
        Immutable tuple of parsed UUIDs.
    """
    items = parse_wire_array(value=value, label=label)
    result = tuple(parse_wire_uuid(value=item) for item in items)
    return result


def parse_wire_object_items[DtoT](
    value: JsonValue,
    parser: Callable[[JsonValue], DtoT],
    *,
    label: str = "Wire field",
) -> tuple[DtoT, ...]:
    """Parse a required wire JSON array into immutable parsed DTO items.

    Args:
        value: Decoded JSON array value.
        parser: Item parser returning one typed DTO.
        label: Field label included in validation errors.
    Return:
        Immutable tuple of parsed DTO items.
    """
    items = parse_wire_array(value=value, label=label)
    result = tuple(parser(item) for item in items)
    return result
