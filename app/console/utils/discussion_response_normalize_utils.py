"""Table-driven v1/v2 payload normalizers for Orchestration Discussion responses."""

from app.console.utils.json_field_utils import as_json_array, as_json_object
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionContextPresetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue

_OPTIONAL_ROUNDTABLE_SEAT_KEYS: tuple[str, ...] = ("c", "d", "e")
_ALL_DISCUSSION_MODEL_SEAT_KEYS: tuple[str, ...] = ("a", "moderator", "b", "c", "d", "e")
_HARNESS_CONSTITUTION_KEYS: tuple[str, ...] = (
    "debaterConstitution",
    "moderatorConstitution",
    "assistantConstitution",
)
_INTERVENTION_NULLABLE_KEYS: tuple[str, ...] = ("kind", "lifecycle", "expectedBoundary")
_EVIDENCE_NULLABLE_KEYS: tuple[str, ...] = (
    "issueId",
    "claimId",
    "contentSha256",
    "modelRelation",
    "evaluatedBy",
    "reasonCode",
    "verifiedAtMs",
)
_SESSION_LIST_KEYS: tuple[str, ...] = (
    "compactions",
    "epochCompletions",
    "planHistory",
    "participantFailures",
    "issues",
    "phasePlans",
    "resolutionDrafts",
    "finalStances",
    "turnAttributions",
    "stepAttributions",
    "epochArchives",
    "assistantReceipts",
    "imagePaths",
)
_SESSION_NULLABLE_KEYS: tuple[str, ...] = (
    "origin",
    "round1Mode",
    "parentSessionId",
    "forkedFromTurnSeq",
    "branchLabel",
    "quotaExhaustedRole",
    "adrReceipt",
    "latestCompletion",
    "pendingExtension",
    "lastInterventionReceipt",
    "spec",
    "currentPhase",
    "currentBaseline",
    "budget",
    "outcomeAxes",
    "pauseReason",
)
_LIST_SUMMARY_NULLABLE_KEYS: tuple[str, ...] = (
    "origin",
    "parentSessionId",
    "forkedFromTurnSeq",
    "branchLabel",
    "latestCompletion",
    "pendingExtension",
    "currentPhase",
    "pauseReason",
    "protocolId",
)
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
    "seats",
    "defaultProfile",
    "defaultProvider",
    "defaultModel",
    "defaultEffect",
)


def _apply_object_defaults(
    *,
    raw: JsonValue,
    nullable_keys: tuple[str, ...] = (),
    list_keys: tuple[str, ...] = (),
    set_none_defaults: tuple[tuple[str, JsonValue], ...] = (),
    setdefault_scalars: tuple[tuple[str, JsonValue], ...] = (),
    bool_false_keys: tuple[str, ...] = (),
    empty_str_keys: tuple[str, ...] = (),
) -> JsonObject | None:
    """Copy a JSON object and materialize omitted/legacy fields without masking invalid types.

    Args:
        raw: Unvalidated JSON value expected to be a mapping object.
        nullable_keys: Keys populated via ``setdefault(key, None)``.
        list_keys: Keys replaced with ``[]`` when missing or explicitly None.
        set_none_defaults: ``(key, default)`` pairs applied when value is missing or None.
        setdefault_scalars: ``(key, default)`` pairs applied only when key is absent.
        bool_false_keys: Keys coerced to False when value is not a bool.
        empty_str_keys: Keys coerced to ``""`` when value is not a str.
    Return:
        Shallow-copied normalized JsonObject, or None when ``raw`` is not a JSON object.
    """
    obj = as_json_object(value=raw)
    if obj is None:
        return None
    copied: JsonObject = dict(obj)
    for key in nullable_keys:
        copied.setdefault(key, None)
    for key in list_keys:
        if copied.get(key) is None:
            empty_list: list[JsonValue] = []
            copied[key] = empty_list
    for key, default_val in set_none_defaults:
        if copied.get(key) is None:
            copied[key] = default_val
    for key, default_val in setdefault_scalars:
        copied.setdefault(key, default_val)
    for key in bool_false_keys:
        if not isinstance(copied.get(key), bool):
            copied[key] = False
    for key in empty_str_keys:
        if not isinstance(copied.get(key), str):
            copied[key] = ""
    return copied


def _normalize_item(
    *,
    raw: JsonValue,
    nullable_keys: tuple[str, ...] = (),
    list_keys: tuple[str, ...] = (),
    setdefault_scalars: tuple[tuple[str, JsonValue], ...] = (),
    bool_false_keys: tuple[str, ...] = (),
) -> JsonValue:
    """Return normalized JSON object or pass non-object values through for strict validation."""
    normalized = _apply_object_defaults(
        raw=raw,
        nullable_keys=nullable_keys,
        list_keys=list_keys,
        setdefault_scalars=setdefault_scalars,
        bool_false_keys=bool_false_keys,
    )
    return normalized if normalized is not None else raw


def normalize_discussion_harness_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 initial-step, constitution, and contextBudgets fields on harness responses.

    Args:
        payload: Raw decoded JSON payload from GET /v1/discussion-harness.
    Return:
        Payload with explicit ``blindParallel`` booleans, constitution strings, and ``contextBudgets``.
    """
    copied = _apply_object_defaults(raw=payload, nullable_keys=("contextBudgets",))
    if copied is None:
        return payload
    if "system" in copied:
        copied["system"] = _normalize_item(
            raw=copied.get("system"),
            setdefault_scalars=tuple((key, "") for key in _HARNESS_CONSTITUTION_KEYS),
        )
    raw_steps = as_json_array(value=copied.get("initialSteps"))
    if raw_steps is not None:
        copied["initialSteps"] = [
            _normalize_item(raw=item, bool_false_keys=("blindParallel",)) for item in raw_steps
        ]
    return copied


def _normalize_assistant_payload(*, raw_assistant: JsonValue) -> JsonValue:
    return _normalize_item(
        raw=raw_assistant,
        nullable_keys=("label",),
        list_keys=("attachedSkills",),
    )


def _normalize_session_seat(*, raw_seat: JsonValue) -> JsonValue:
    seat_copy = _apply_object_defaults(
        raw=raw_seat,
        nullable_keys=("label", "assistant"),
        list_keys=("attachedSkills",),
        setdefault_scalars=(("assistantCount", 0),),
    )
    if seat_copy is None:
        return raw_seat
    if seat_copy.get("assistant") is not None:
        seat_copy["assistant"] = _normalize_assistant_payload(
            raw_assistant=seat_copy.get("assistant")
        )
    return seat_copy


def _normalize_session_spec(*, raw_spec: JsonValue) -> JsonValue:
    spec_copy = _apply_object_defaults(
        raw=raw_spec,
        set_none_defaults=(("contextPreset", DiscussionContextPresetEnum.STANDARD.value),),
    )
    if spec_copy is None:
        return raw_spec
    raw_participants = as_json_array(value=spec_copy.get("participants"))
    if raw_participants is not None:
        normalized_participants: list[JsonValue] = []
        for item in raw_participants:
            seat_copy = _apply_object_defaults(raw=item)
            if seat_copy is None:
                normalized_participants.append(item)
                continue
            if seat_copy.get("assistant") is not None:
                seat_copy["assistant"] = _normalize_assistant_payload(
                    raw_assistant=seat_copy.get("assistant")
                )
            normalized_participants.append(seat_copy)
        spec_copy["participants"] = normalized_participants
    return spec_copy


def _normalize_session_models(*, raw_models: JsonValue) -> JsonValue:
    models_copy = _apply_object_defaults(
        raw=raw_models,
        nullable_keys=_OPTIONAL_ROUNDTABLE_SEAT_KEYS,
    )
    if models_copy is None:
        return raw_models
    for role in _ALL_DISCUSSION_MODEL_SEAT_KEYS:
        if models_copy.get(role) is not None:
            models_copy[role] = _normalize_session_seat(raw_seat=models_copy.get(role))
    return models_copy


def _normalize_applied_personas(*, raw_personas: JsonValue) -> JsonObject:
    persona_obj = as_json_object(value=raw_personas) or {}
    return {
        role: _apply_object_defaults(
            raw=persona_obj.get(role),
            empty_str_keys=("instructions",),
        )
        for role in _ALL_DISCUSSION_MODEL_SEAT_KEYS
    }


def _normalize_outcome_axes(*, raw_outcome: JsonValue) -> JsonValue:
    outcome_copy = _apply_object_defaults(
        raw=raw_outcome,
        list_keys=("unresolvedQuestions", "evidenceReceipts"),
    )
    if outcome_copy is None:
        return raw_outcome
    raw_questions = outcome_copy.get("unresolvedQuestions")
    if isinstance(raw_questions, list):
        outcome_copy["unresolvedQuestions"] = [
            _normalize_item(raw=item, nullable_keys=("reasonCode",)) for item in raw_questions
        ]
    raw_evidence = outcome_copy.get("evidenceReceipts")
    if isinstance(raw_evidence, list):
        outcome_copy["evidenceReceipts"] = [
            _normalize_item(raw=item, nullable_keys=_EVIDENCE_NULLABLE_KEYS)
            for item in raw_evidence
        ]
    return outcome_copy


def _normalize_origin(*, raw_origin: JsonValue) -> JsonValue:
    origin_copy = _apply_object_defaults(raw=raw_origin)
    if origin_copy is None:
        return raw_origin
    opener = as_json_object(value=origin_copy.get("openedBy"))
    if opener is not None and opener.get("kind") == "member":
        origin_copy["openedBy"] = _normalize_item(
            raw=opener,
            nullable_keys=("teamId", "organizationId"),
        )
    return origin_copy


def normalize_discussion_session_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 session fields so legacy DB rows validate strictly.

    Args:
        payload: Raw decoded JSON payload for one DiscussionSessionResponse.
    Return:
        Normalized session JSON object with explicit v2 nullable and default fields.
    """
    copied = _apply_object_defaults(
        raw=payload,
        nullable_keys=_SESSION_NULLABLE_KEYS,
        list_keys=_SESSION_LIST_KEYS,
        set_none_defaults=(
            ("specRevision", 0),
            ("contextPreset", DiscussionContextPresetEnum.STANDARD.value),
        ),
        bool_false_keys=("enableUiMockups",),
    )
    if copied is None:
        return payload
    copied["origin"] = _normalize_origin(raw_origin=copied["origin"])
    if "models" in copied:
        copied["models"] = _normalize_session_models(raw_models=copied.get("models"))
    raw_steps = as_json_array(value=copied.get("steps"))
    if raw_steps is not None:
        copied["steps"] = [
            _normalize_item(raw=item, bool_false_keys=("blindParallel",)) for item in raw_steps
        ]
    raw_turns = as_json_array(value=copied.get("turns"))
    if raw_turns is not None:
        copied["turns"] = [
            _normalize_item(raw=item, nullable_keys=("latencyMs",)) for item in raw_turns
        ]
    active_step = copied.get("activeStep")
    if active_step is not None:
        active_step = _normalize_item(
            raw=active_step,
            nullable_keys=("participantId", "phaseId"),
        )
        copied["activeStep"] = active_step
    raw_active_steps = as_json_array(value=copied.get("activeSteps"))
    if raw_active_steps is None:
        empty_active: list[JsonValue] = []
        copied["activeSteps"] = [active_step] if active_step is not None else empty_active
    else:
        copied["activeSteps"] = [
            _normalize_item(raw=item, nullable_keys=("participantId", "phaseId"))
            for item in raw_active_steps
        ]
    copied["personas"] = _normalize_applied_personas(raw_personas=copied.get("personas"))
    raw_receipts = as_json_array(value=copied.get("assistantReceipts"))
    if raw_receipts is not None:
        copied["assistantReceipts"] = [
            _normalize_item(
                raw=item,
                nullable_keys=("reasonCode", "latencyMs"),
                setdefault_scalars=(("budgetSettled", False),),
            )
            for item in raw_receipts
        ]
    raw_plans = as_json_array(value=copied.get("planHistory"))
    if raw_plans is not None:
        copied["planHistory"] = [
            _normalize_item(raw=entry, list_keys=("citedPaths", "launches")) for entry in raw_plans
        ]
    if copied.get("spec") is not None:
        copied["spec"] = _normalize_session_spec(raw_spec=copied.get("spec"))
    if copied.get("outcomeAxes") is not None:
        copied["outcomeAxes"] = _normalize_outcome_axes(raw_outcome=copied.get("outcomeAxes"))
    if copied.get("lastInterventionReceipt") is not None:
        copied["lastInterventionReceipt"] = _normalize_item(
            raw=copied.get("lastInterventionReceipt"),
            nullable_keys=_INTERVENTION_NULLABLE_KEYS,
        )
    return copied


def normalize_discussion_list_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 branch summary fields on session list responses.

    Args:
        payload: Raw decoded JSON payload from GET /v1/discussions.
    Return:
        Normalized list payload with explicit branch summary keys.
    """
    copied = _apply_object_defaults(raw=payload)
    if copied is None:
        return payload
    raw_sessions = as_json_array(value=copied.get("sessions"))
    if raw_sessions is not None:
        normalized_sessions: list[JsonValue] = []
        for item in raw_sessions:
            summary_copy = _apply_object_defaults(
                raw=item,
                nullable_keys=_LIST_SUMMARY_NULLABLE_KEYS,
                set_none_defaults=(
                    ("planCount", 0),
                    ("specRevision", 0),
                    ("contextPreset", DiscussionContextPresetEnum.STANDARD.value),
                ),
            )
            if summary_copy is None:
                normalized_sessions.append(item)
                continue
            summary_copy["origin"] = _normalize_origin(raw_origin=summary_copy["origin"])
            if "models" in summary_copy:
                summary_copy["models"] = _normalize_session_models(
                    raw_models=summary_copy.get("models")
                )
            if summary_copy.get("participantCount") is None:
                models_dict = as_json_object(value=summary_copy.get("models"))
                extra_count = (
                    sum(
                        1
                        for key in _OPTIONAL_ROUNDTABLE_SEAT_KEYS
                        if models_dict.get(key) is not None
                    )
                    if models_dict is not None
                    else 0
                )
                summary_copy["participantCount"] = 3 + extra_count
            normalized_sessions.append(summary_copy)
        copied["sessions"] = normalized_sessions
    return copied


def normalize_discussion_persona_item_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional string/seats/pack preset fields on one Orchestration persona item.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaItem.
    Return:
        Normalized persona item JSON object.
    """
    copied = _apply_object_defaults(
        raw=payload,
        nullable_keys=_PERSONA_ITEM_NULLABLE_KEYS,
        list_keys=("seatConfigs",),
        empty_str_keys=("description", "instructions"),
    )
    if copied is None:
        return payload
    raw_categories = as_json_array(value=copied.get("categories"))
    if raw_categories is None or len(raw_categories) == 0:
        default_categories: list[JsonValue] = ["미분류"]
        copied["categories"] = default_categories
    raw_seats = copied.get("seats")
    if raw_seats is not None:
        copied["seats"] = _normalize_item(
            raw=raw_seats,
            nullable_keys=_OPTIONAL_ROUNDTABLE_SEAT_KEYS,
            list_keys=("extraDebaters",),
        )
    raw_defaults = copied.get("packDefaults")
    copied["packDefaults"] = (
        None
        if raw_defaults is None
        else _normalize_item(raw=raw_defaults, nullable_keys=_PACK_DEFAULTS_NULLABLE_KEYS)
    )
    seat_configs_arr = as_json_array(value=copied.get("seatConfigs"))
    if seat_configs_arr is not None:
        copied["seatConfigs"] = [
            _normalize_item(
                raw=entry,
                nullable_keys=_PACK_SEAT_NULLABLE_KEYS,
                list_keys=("attachedSkills", "assistantSkills"),
            )
            for entry in seat_configs_arr
        ]
    return copied


def normalize_discussion_persona_list_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize every persona item returned by GET /v1/discussion-personas.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaListResponse.
    Return:
        Normalized persona list JSON object.
    """
    copied = _apply_object_defaults(raw=payload)
    if copied is None:
        return payload
    raw_personas = as_json_array(value=copied.get("personas"))
    if raw_personas is not None:
        copied["personas"] = [
            normalize_discussion_persona_item_payload(payload=item) for item in raw_personas
        ]
    return copied
