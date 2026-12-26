"""Fill the keys that Orchestration leaves out of Discussion JSON when they are empty.

The Rust wire structs send every field except the ones listed here, which carry
``skip_serializing_if``. Any other missing key is a contract violation and stays rejected.
"""

from app.console.utils.json_field_utils import as_json_array, as_json_object
from app.shared.types.base_types import JsonObject, JsonValue

_OPTIONAL_SEAT_KEYS: tuple[str, ...] = ("c", "d", "e")
_OPENER_NULLABLE_KEYS: tuple[str, ...] = ("teamId", "organizationId")
_PACK_DEFAULTS_NULLABLE_KEYS: tuple[str, ...] = (
    "moderatorPromptId",
    "maxRounds",
    "enableWebSearch",
    "round1Mode",
)
_PACK_SEAT_NULLABLE_KEYS: tuple[str, ...] = (
    "personaId",
    "profileId",
    "provider",
    "modelId",
    "effect",
    "assistantCount",
    "assistantProvider",
    "assistantModelId",
    "assistantEffect",
)
_PERSONA_ITEM_NULLABLE_KEYS: tuple[str, ...] = (
    "defaultProfile",
    "defaultProvider",
    "defaultModel",
    "defaultEffect",
    "packDefaults",
)


def _fill_omitted(
    *,
    raw: JsonValue,
    nullable_keys: tuple[str, ...],
    list_keys: tuple[str, ...],
) -> JsonValue:
    """Return a JSON object with its omitted keys filled; other values pass to strict validation."""
    obj = as_json_object(value=raw)
    if obj is None:
        return raw
    empty_lists: dict[str, JsonValue] = {key: [] for key in list_keys}
    return {**dict.fromkeys(nullable_keys), **empty_lists, **obj}


def _fill_items(
    *,
    raw_items: JsonValue,
    nullable_keys: tuple[str, ...],
    list_keys: tuple[str, ...],
) -> JsonValue:
    """Fill the omitted keys of every object in a JSON array."""
    items = as_json_array(value=raw_items)
    if items is None:
        return raw_items
    return [
        _fill_omitted(raw=item, nullable_keys=nullable_keys, list_keys=list_keys) for item in items
    ]


def _fill_models(*, raw_models: JsonValue) -> JsonValue:
    models = as_json_object(value=raw_models)
    if models is None:
        return raw_models
    seats: JsonObject = {
        role: _fill_omitted(raw=seat, nullable_keys=(), list_keys=("attachedSkills",))
        for role, seat in models.items()
    }
    return {**dict.fromkeys(_OPTIONAL_SEAT_KEYS), **seats}


def _fill_origin(*, raw_origin: JsonValue) -> JsonValue:
    origin = as_json_object(value=raw_origin)
    if origin is None:
        return raw_origin
    opener = as_json_object(value=origin.get("openedBy"))
    if opener is None or opener.get("kind") != "member":
        return raw_origin
    filled = _fill_omitted(raw=opener, nullable_keys=_OPENER_NULLABLE_KEYS, list_keys=())
    return {**origin, "openedBy": filled}


def normalize_discussion_session_payload(*, payload: JsonValue) -> JsonValue:
    """Fill the keys Orchestration omits on one Discussion session.

    Args:
        payload: Raw decoded JSON payload for one DiscussionSessionResponse.
    Return:
        Session JSON object with every key the strict schema requires.
    """
    session = as_json_object(value=payload)
    if session is None:
        return payload
    return {
        "round1Mode": None,
        **session,
        "origin": _fill_origin(raw_origin=session.get("origin")),
        "models": _fill_models(raw_models=session.get("models")),
        "personas": _fill_omitted(
            raw=session.get("personas"), nullable_keys=_OPTIONAL_SEAT_KEYS, list_keys=()
        ),
    }


def normalize_discussion_list_payload(*, payload: JsonValue) -> JsonValue:
    """Fill the keys Orchestration omits on Discussion session summaries.

    Args:
        payload: Raw decoded JSON payload from GET /v1/discussions.
    Return:
        List payload whose summaries carry every key the strict schema requires.
    """
    listing = as_json_object(value=payload)
    sessions = as_json_array(value=listing.get("sessions")) if listing is not None else None
    if listing is None or sessions is None:
        return payload
    filled: list[JsonValue] = []
    for item in sessions:
        summary = as_json_object(value=item)
        if summary is None:
            filled.append(item)
            continue
        filled.append(
            {
                **summary,
                "origin": _fill_origin(raw_origin=summary.get("origin")),
                "models": _fill_models(raw_models=summary.get("models")),
            }
        )
    return {**listing, "sessions": filled}


def normalize_discussion_persona_item_payload(*, payload: JsonValue) -> JsonValue:
    """Fill the keys Orchestration omits on one persona item.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaItem.
    Return:
        Persona JSON object with every key the strict schema requires.
    """
    persona = as_json_object(value=payload)
    if persona is None:
        return payload
    raw_seat_configs: JsonValue = persona.get("seatConfigs", [])
    return {
        **dict.fromkeys(_PERSONA_ITEM_NULLABLE_KEYS),
        **persona,
        "seats": _fill_omitted(
            raw=persona.get("seats"),
            nullable_keys=_OPTIONAL_SEAT_KEYS,
            list_keys=("extraDebaters",),
        ),
        "packDefaults": _fill_omitted(
            raw=persona.get("packDefaults"),
            nullable_keys=_PACK_DEFAULTS_NULLABLE_KEYS,
            list_keys=(),
        ),
        "seatConfigs": _fill_items(
            raw_items=raw_seat_configs,
            nullable_keys=_PACK_SEAT_NULLABLE_KEYS,
            list_keys=("attachedSkills", "assistantSkills"),
        ),
    }


def normalize_discussion_persona_list_payload(*, payload: JsonValue) -> JsonValue:
    """Fill the keys Orchestration omits on every persona of a list.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaListResponse.
    Return:
        Persona list JSON object.
    """
    listing = as_json_object(value=payload)
    personas = as_json_array(value=listing.get("personas")) if listing is not None else None
    if listing is None or personas is None:
        return payload
    return {
        **listing,
        "personas": [normalize_discussion_persona_item_payload(payload=item) for item in personas],
    }
