"""Shared Orchestration exchange forwarding, path segment validation, and v1/v2 normalizers."""

from collections.abc import Callable, Mapping, Sequence
from urllib.parse import quote

from fastapi import status
from pydantic import ValidationError

from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_invalid_error,
)
from app.console.schema.discussion.console_discussion_multiparty_schema import (
    DiscussionParticipantSpecInputSchema,
    ParticipantModelSwapInputSchema,
)
from app.console.schema.discussion.console_discussion_persona_schema import (
    UpsertModeratorSystemPromptRequest,
)
from app.console.schema.discussion.console_discussion_schema import (
    DiscussionModelsInputSchema,
    DiscussionSeatAssistantInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.console.utils.json_field_utils import as_json_array, as_json_object, optional_non_empty_str
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    BuiltinModeratorPromptIdEnum,
    DiscussionBudgetEnum,
    DiscussionContextPresetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange
from app.shared.utils.model_policy import is_retired_model

type PayloadNormalizer = Callable[[JsonValue], JsonValue]

DISCUSSION_DEFAULT_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_RESPONSE_BYTES),
    max_request_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_REQUEST_BYTES),
    timeout_seconds=float(DiscussionBudgetEnum.EXCHANGE_TIMEOUT_SECONDS),
    unbounded_read_timeout=False,
)

DISCUSSION_SYNTHESIS_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_RESPONSE_BYTES),
    max_request_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_REQUEST_BYTES),
    timeout_seconds=float(DiscussionBudgetEnum.PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS),
    unbounded_read_timeout=False,
)


def collect_discussion_providers(
    *,
    models: DiscussionModelsInputSchema | None = None,
    participants: Sequence[DiscussionParticipantSpecInputSchema] | None = None,
    participant_model_swaps: Sequence[ParticipantModelSwapInputSchema] = (),
) -> tuple[str, ...]:
    """Collect deduplicated CLI provider keys referenced by Discussion seats, assistants, and swaps.

    Args:
        models: Optional 3-to-6-seat Discussion models input payload.
        participants: Optional multi-party Discussion participant roster input.
        participant_model_swaps: Optional replacement seat model swaps on resume.
    Return:
        Ordered tuple of distinct provider identifiers referenced by the request.
    """
    providers: list[str] = []
    if models is not None:
        for seat in (models.a, models.moderator, models.b, models.c, models.d, models.e):
            if seat is None:
                continue
            providers.append(str(seat.provider))
            if seat.assistant_count > 0 and seat.assistant is not None:
                providers.append(str(seat.assistant.provider))
    if participants is not None:
        for participant in participants:
            providers.append(str(participant.provider))
            if participant.assistant_count > 0 and participant.assistant is not None:
                providers.append(str(participant.assistant.provider))
    for swap in participant_model_swaps:
        providers.append(str(swap.provider))
    result = tuple(dict.fromkeys(providers))
    return result


def validate_discussion_path_segment(*, raw_id: str, label: str) -> str:
    """Validate and URL-encode a Discussion session or persona path segment cleanly.

    Args:
        raw_id: Raw path identifier supplied by the caller.
        label: Human-readable entity label used in error messages.
    Return:
        Validated URL-escaped path segment.
    """
    trimmed = raw_id.strip()
    if not trimmed or len(trimmed) > 128 or "/" in trimmed or "\\" in trimmed or ".." in trimmed:
        raise console_bad_request_error(f"Invalid discussion {label} identifier")
    if any(ord(ch) < 32 for ch in trimmed):
        raise console_bad_request_error(f"Invalid discussion {label} identifier")
    result = quote(trimmed, safe="")
    return result


_OPTIONAL_ROUNDTABLE_SEAT_KEYS: tuple[str, ...] = ("c", "d", "e")
_ALL_DISCUSSION_MODEL_SEAT_KEYS: tuple[str, ...] = ("a", "moderator", "b", "c", "d", "e")


def _validate_seat_base(*, role: str, seat: DiscussionSeatSpecInputSchema) -> None:
    """Validate non-empty seat tokens and reject retired primary seat models.

    Args:
        role: Discussion seat role label (``a``, ``moderator``, ``b``, ``c``, ``d``, or ``e``).
        seat: Client-supplied seat configuration.
    Return:
        None.
    """
    if not seat.id.strip() or not seat.model_id.strip() or not seat.effect.strip():
        raise console_invalid_error(
            message=f"discussion seat '{role}' id, modelId, and effect must be non-empty"
        )
    for field_name, candidate in (("id", seat.id), ("modelId", seat.model_id)):
        if is_retired_model(model=candidate):
            raise console_invalid_error(
                message=(
                    f"discussion seat '{role}' {field_name} '{candidate}' is retired "
                    "(GPT-5.x, GPT-6 Sol, and Gemini 3.8 Flash are retired)"
                )
            )


def _validate_moderator_seat(*, seat: DiscussionSeatSpecInputSchema) -> None:
    """Enforce the Moderator solo invariant (0 assistants, null assistant spec).

    Args:
        seat: Client-supplied Moderator seat configuration.
    Return:
        None.
    """
    if seat.assistant_count > 0 or seat.assistant is not None:
        raise console_invalid_error(
            message="Moderator seat cannot configure assistants; Moderator always runs solo."
        )


def _validate_assistant_spec(*, role: str, assistant: DiscussionSeatAssistantInputSchema) -> None:
    """Validate non-empty debater assistant tokens and reject retired assistant models.

    Args:
        role: Debater seat role label (``a``, ``b``, ``c``, ``d``, or ``e``).
        assistant: Configured backstage assistant model specification.
    Return:
        None.
    """
    if not assistant.id.strip() or not assistant.model_id.strip() or not assistant.effect.strip():
        raise console_invalid_error(
            message=f"discussion seat '{role}' assistant id, modelId, and effect must be non-empty"
        )
    for field_name, candidate in (("id", assistant.id), ("modelId", assistant.model_id)):
        if is_retired_model(model=candidate):
            raise console_invalid_error(
                message=(
                    f"discussion seat '{role}' assistant {field_name} '{candidate}' is retired "
                    "(GPT-5.x, GPT-6 Sol, and Gemini 3.8 Flash are retired)"
                )
            )


def _validate_debater_assistant(*, role: str, seat: DiscussionSeatSpecInputSchema) -> None:
    """Validate backstage assistant count and model specification for debater seats A through E.

    Args:
        role: Debater seat role label (``a``, ``b``, ``c``, ``d``, or ``e``).
        seat: Client-supplied debater seat configuration.
    Return:
        None.
    """
    if seat.assistant_count == 0:
        return
    if seat.assistant is None:
        raise console_invalid_error(
            message=f"discussion seat '{role}' assistant spec is required when assistantCount >= 1"
        )
    _validate_assistant_spec(role=role, assistant=seat.assistant)


def _normalize_attached_skills_list(
    *, raw_skills: Sequence[str], owner_label: str
) -> list[JsonValue]:
    """Trim, strip leading ``$``, validate, and deduplicate seat/assistant skill IDs preserving order.

    Args:
        raw_skills: Client-supplied seat or assistant skill identifiers.
        owner_label: Seat or participant label used in validation error messages.
    Return:
        Ordered deduplicated JSON list of normalized skill identifiers.
    """
    max_id_chars = int(DiscussionBudgetEnum.MAX_SKILL_ID_CHARS)
    deduped: list[JsonValue] = []
    seen: set[str] = set()
    for raw_skill in raw_skills:
        cleaned = raw_skill.strip().lstrip("$").strip()
        if (
            not cleaned
            or len(cleaned) > max_id_chars
            or "\x00" in cleaned
            or any(ord(ch) < 32 for ch in cleaned)
        ):
            raise console_invalid_error(
                message=f"{owner_label} attachedSkill identifier '{raw_skill}' is invalid"
            )
        if cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    return deduped


def _serialize_validated_seat(*, role: str, seat: DiscussionSeatSpecInputSchema) -> JsonObject:
    """Validate one Discussion seat and serialize its canonical Orchestration wire object.

    Args:
        role: Discussion seat role label (``a``, ``moderator``, ``b``, ``c``, ``d``, or ``e``).
        seat: Client-supplied seat configuration.
    Return:
        Canonical camelCase JSON object with normalized ``assistantCount``, ``assistant``, and
        ``attachedSkills``.
    """
    _validate_seat_base(role=role, seat=seat)
    if role == "moderator":
        _validate_moderator_seat(seat=seat)
    else:
        _validate_debater_assistant(role=role, seat=seat)
    normalized_assistant: JsonValue = None
    if seat.assistant_count > 0 and seat.assistant is not None:
        assistant_dump: JsonObject = dict(seat.assistant.model_dump(mode="json", by_alias=True))
        assistant_dump["attachedSkills"] = _normalize_attached_skills_list(
            raw_skills=seat.assistant.attached_skills,
            owner_label=f"discussion seat '{role}' assistant",
        )
        normalized_assistant = assistant_dump
    normalized_seat_skills = _normalize_attached_skills_list(
        raw_skills=seat.attached_skills,
        owner_label=f"discussion seat '{role}'",
    )
    result: JsonObject = {
        "id": seat.id,
        "label": seat.label,
        "provider": str(seat.provider),
        "modelId": seat.model_id,
        "effect": seat.effect,
        "assistantCount": seat.assistant_count,
        "assistant": normalized_assistant,
        "attachedSkills": normalized_seat_skills,
    }
    return result


def active_discussion_model_debater_count(*, models: DiscussionModelsInputSchema) -> int:
    """Count active debater seats (2..=5) configured inside a Discussion models payload.

    Args:
        models: Validated client-supplied 3-to-6-seat models configuration.
    Return:
        Total active debater seat count across seats ``a``, ``b``, and optional ``c``, ``d``, ``e``.
    """
    extra_seats = (models.c, models.d, models.e)
    count = 2 + sum(1 for seat in extra_seats if seat is not None)
    return count


def _validate_optional_roundtable_contiguity(*, models: DiscussionModelsInputSchema) -> None:
    """Enforce contiguous optional Roundtable seat ordering (c before d, c and d before e).

    Args:
        models: Client-supplied 3-to-6-seat models configuration.
    Return:
        None. Raises console_invalid_error when optional seats contain gaps.
    """
    if models.d is not None and models.c is None:
        raise console_invalid_error(
            message="Discussion seat 'd' requires seat 'c' to be configured contiguously."
        )
    if models.e is not None and (models.c is None or models.d is None):
        raise console_invalid_error(
            message="Discussion seat 'e' requires seats 'c' and 'd' to be configured contiguously."
        )


def validate_and_serialize_discussion_models(*, models: DiscussionModelsInputSchema) -> JsonObject:
    """Validate all active Discussion seats (3..=6) and return canonical Orchestration models JSON.

    Args:
        models: Three-to-six-seat model configuration supplied on create, resume, or fork.
    Return:
        Canonical JSON object for ``models`` with contiguity and Moderator solo invariants
        enforced and ``assistant`` normalized to ``None`` whenever ``assistantCount == 0``.
    """
    _validate_optional_roundtable_contiguity(models=models)
    result: JsonObject = {
        "a": _serialize_validated_seat(role="a", seat=models.a),
        "moderator": _serialize_validated_seat(role="moderator", seat=models.moderator),
        "b": _serialize_validated_seat(role="b", seat=models.b),
    }
    optional_seats: tuple[tuple[str, DiscussionSeatSpecInputSchema | None], ...] = (
        ("c", models.c),
        ("d", models.d),
        ("e", models.e),
    )
    for role, seat in optional_seats:
        if seat is not None:
            result[role] = _serialize_validated_seat(role=role, seat=seat)
    return result


def validate_and_serialize_discussion_participants(
    *, participants: list[DiscussionParticipantSpecInputSchema]
) -> list[JsonValue]:
    """Validate a v0.2 multi-party roster (2..=8 debaters + 1 moderator) and serialize to JSON.

    Enforces unique participantId, debater-only Persona separation (AC05), moderator solo rule,
    and active (non-retired) model policy. Orchestration enforces the authoritative catalog
    assistant pool.

    Args:
        participants: Client-supplied multi-party participant specs.
    Return:
        Canonical JSON list ready for Orchestration ``POST /v1/discussions`` or ``/fork``.
    """
    seen_ids: set[str] = set()
    debater_count = 0
    moderator_count = 0
    serialized: list[JsonValue] = []

    for seat in participants:
        pid = seat.participant_id.strip()
        display_name = seat.display_name.strip()
        model_id = seat.model_id.strip()
        effect = seat.effect.strip()
        if not pid or not display_name or not model_id or not effect:
            raise console_invalid_error(
                message="participantId, displayName, modelId, and effect must be non-empty"
            )
        if pid in seen_ids:
            raise console_invalid_error(
                message=f"duplicate participantId '{pid}' is not allowed in roster"
            )
        seen_ids.add(pid)
        if is_retired_model(model=model_id):
            raise console_invalid_error(
                message=f"participant '{pid}' modelId '{model_id}' is retired"
            )
        role_str = str(seat.role)
        if role_str == "moderator":
            moderator_count += 1
            if seat.assistant_count > 0 or seat.assistant is not None:
                raise console_invalid_error(
                    message="Moderator seat cannot configure assistants; Moderator always runs solo."
                )
        else:
            debater_count += 1
            if (
                seat.moderator_system_prompt_id is not None
                and seat.moderator_system_prompt_id.strip()
            ):
                raise console_invalid_error(
                    message=(
                        f"debater '{pid}' cannot set moderatorSystemPromptId; "
                        "only the Moderator seat may bind a system prompt"
                    )
                )
            if seat.assistant_count > 0:
                if seat.assistant is None:
                    raise console_invalid_error(
                        message=f"debater '{pid}' requires assistant spec when assistantCount >= 1"
                    )
                if (
                    not seat.assistant.id.strip()
                    or not seat.assistant.model_id.strip()
                    or not seat.assistant.effect.strip()
                ):
                    raise console_invalid_error(
                        message=(
                            f"debater '{pid}' assistant id, modelId, and effect must be non-empty"
                        )
                    )
                for field_name, candidate in (
                    ("id", seat.assistant.id),
                    ("modelId", seat.assistant.model_id),
                ):
                    if is_retired_model(model=candidate):
                        raise console_invalid_error(
                            message=(
                                f"debater '{pid}' assistant {field_name} '{candidate}' is retired"
                            )
                        )

        normalized_assistant: JsonValue = None
        if role_str != "moderator" and seat.assistant_count > 0 and seat.assistant is not None:
            assistant_dump: JsonObject = dict(seat.assistant.model_dump(mode="json", by_alias=True))
            assistant_dump["attachedSkills"] = _normalize_attached_skills_list(
                raw_skills=seat.assistant.attached_skills,
                owner_label=f"debater '{pid}' assistant",
            )
            normalized_assistant = assistant_dump
        ref_scope_json: JsonValue = (
            seat.reference_scope.model_dump(mode="json", by_alias=True, exclude_none=True)
            if seat.reference_scope is not None
            else None
        )
        seat_skills: list[JsonValue] = []
        if seat.attached_skills:
            for raw_skill in seat.attached_skills:
                cleaned_skill = raw_skill.strip()
                if (
                    not cleaned_skill
                    or len(cleaned_skill) > int(DiscussionBudgetEnum.MAX_SKILL_ID_CHARS)
                    or "\x00" in cleaned_skill
                ):
                    raise console_invalid_error(
                        message=f"participant '{pid}' attachedSkill identifier is invalid"
                    )
                seat_skills.append(cleaned_skill)
        entry: JsonObject = {
            "participantId": pid,
            "displayName": display_name,
            "role": role_str,
            "provider": str(seat.provider),
            "modelId": model_id,
            "effect": effect,
            "modelHistory": [],
            "personaId": seat.persona_id.strip()
            if seat.persona_id and seat.persona_id.strip()
            else None,
            "personaSnapshot": None,
            "moderatorSystemPromptId": (
                seat.moderator_system_prompt_id.strip()
                if role_str == "moderator"
                and seat.moderator_system_prompt_id
                and seat.moderator_system_prompt_id.strip()
                else None
            ),
            "moderatorSystemPromptSnapshot": None,
            "attachedSkills": seat_skills,
            "referenceScope": ref_scope_json,
            "assistantCount": 0 if role_str == "moderator" else seat.assistant_count,
            "assistant": normalized_assistant,
        }
        serialized.append(entry)

    if moderator_count != 1:
        raise console_invalid_error(message="Discussion roster must contain exactly 1 moderator.")
    if debater_count < 2 or debater_count > 8:
        raise console_invalid_error(
            message="Discussion roster must contain between 2 and 8 debaters."
        )
    return serialized


def validate_discussion_call_budget(
    *,
    debater_count: int,
    total_call_budget: int | None,
) -> None:
    """Enforce the v0.2 closing-safe budget floor (2N + 3) and upper cap (256).

    Args:
        debater_count: Validated debater count N (2..=8).
        total_call_budget: Optional user-requested total model call limit.
    Return:
        None.
    """
    if total_call_budget is None:
        return
    min_floor = 2 * debater_count + 3
    max_cap = int(DiscussionBudgetEnum.MAX_TOTAL_CALL_BUDGET)
    if total_call_budget < min_floor or total_call_budget > max_cap:
        raise console_invalid_error(
            message=(
                f"Discussion totalCallBudget ({total_call_budget}) must be at least "
                f"2N+3 ({min_floor} for N={debater_count}) and at most {max_cap}."
            )
        )


_BUILTIN_MODERATOR_PROMPT_IDS: tuple[str, ...] = tuple(
    item.value for item in BuiltinModeratorPromptIdEnum
)


def validate_moderator_prompt_not_builtin(*, prompt_id: str) -> str:
    """Validate a custom Moderator system prompt ID and reject built-in preset collisions.

    Args:
        prompt_id: Candidate custom Moderator system prompt identifier.
    Return:
        Trimmed validated prompt identifier.
    """
    trimmed = prompt_id.strip()
    if not trimmed or len(trimmed) > 64:
        raise console_invalid_error(
            message="Moderator system prompt id must be between 1 and 64 characters."
        )
    if not all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in trimmed):
        raise console_invalid_error(
            message="Moderator system prompt id must use only ASCII alphanumeric, '-', or '_'."
        )
    if trimmed.casefold() in _BUILTIN_MODERATOR_PROMPT_IDS:
        raise console_invalid_error(
            message=(
                f"Moderator system prompt id '{trimmed}' collides with a protected built-in preset."
            )
        )
    return trimmed


def validate_and_serialize_moderator_prompt_upsert(
    *,
    request: UpsertModeratorSystemPromptRequest,
) -> dict[str, JsonValue]:
    """Validate a Moderator system prompt upsert payload before forwarding to Orchestration.

    Args:
        request: Client-supplied Moderator system prompt upsert request.
    Return:
        Validated JSON request body ready for Orchestration.
    """
    body: dict[str, JsonValue] = {}
    if request.prompt_id is not None and request.prompt_id.strip():
        body["promptId"] = validate_moderator_prompt_not_builtin(prompt_id=request.prompt_id)
    display_name = request.display_name.strip()
    if not display_name or any(ord(ch) < 32 for ch in display_name):
        raise console_invalid_error(
            message="Moderator system prompt displayName must be non-empty without control chars."
        )
    description = request.description.strip()
    if "\x00" in description:
        raise console_invalid_error(message="Moderator system prompt description is invalid.")
    instructions = request.instructions.strip()
    if not instructions or "\x00" in instructions:
        raise console_invalid_error(
            message="Moderator system prompt instructions must be non-empty without NUL bytes."
        )
    body["displayName"] = display_name
    body["description"] = description
    if request.protocol_kind is not None and request.protocol_kind.strip():
        protocol_kind = request.protocol_kind.strip()
        if any(ord(ch) < 32 for ch in protocol_kind):
            raise console_invalid_error(message="Moderator system prompt protocolKind is invalid.")
        body["protocolKind"] = protocol_kind
    body["instructions"] = instructions
    return body


def normalize_adr_vault_path(*, raw_path: str) -> str:
    """Normalize and validate a Vault-relative Markdown path for ADR persistence.

    Args:
        raw_path: User-reviewed Markdown target path inside the Alexandria vault.
    Return:
        Clean Vault-relative ``.md`` path without traversal or control characters.
    """
    trimmed = raw_path.strip()
    if not trimmed or any(ord(ch) < 32 for ch in trimmed):
        raise console_bad_request_error("ADR path must be a clean non-empty Vault relative path")
    if trimmed.startswith("/") or "\\" in trimmed:
        raise console_bad_request_error("ADR path must be relative to the Vault root")
    normalized = trimmed if trimmed.lower().endswith(".md") else f"{trimmed}.md"
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts) or normalized == ".md":
        raise console_bad_request_error("ADR path contains invalid directory segments")
    result = normalized
    return result


def upstream_error_from_exchange(*, exchange: UpstreamJsonExchange) -> OrchestrationExcept:
    """Translate an unexpected Orchestration JSON/status failure into OrchestrationExcept.

    Args:
        exchange: Captured upstream HTTP status code and decoded JSON body.
    Return:
        Structured OrchestrationExcept preserving status, code, message, and retryable flag.
    """
    obj = as_json_object(value=exchange.payload) or {}
    code = optional_non_empty_str(value=obj.get("code")) or "ORCHESTRATION_REQUEST_FAILED"
    message = (
        optional_non_empty_str(value=obj.get("message"))
        or optional_non_empty_str(value=obj.get("detail"))
        or f"Orchestration discussion request failed with HTTP {exchange.status_code}"
    )
    raw_retryable = obj.get("retryable")
    retryable = raw_retryable if isinstance(raw_retryable, bool) else False
    result = OrchestrationExcept(
        status_code=exchange.status_code,
        code=code,
        message=message,
        retryable=retryable,
    )
    return result


def validate_discussion_response_model[SchemaT: StrictSchemaModel](
    *,
    model: type[SchemaT],
    payload: JsonValue,
) -> SchemaT:
    """Validate an Orchestration JSON response against a strict Gateway schema.

    Args:
        model: Target StrictSchemaModel subclass.
        payload: Normalized JSON value returned by Orchestration.
    Return:
        Validated schema model instance.
    """
    try:
        validated = model.model_validate(payload)
    except ValidationError as error:
        summary_parts = [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['type']}"
            for item in error.errors(include_input=False, include_url=False)
        ]
        sanitized = "; ".join(summary_parts) if summary_parts else "schema_validation_failed"
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_INVALID_PAYLOAD",
            message=f"Upstream Orchestration returned invalid discussion payload ({sanitized})",
            retryable=False,
        ) from error
    result = validated
    return result


def _normalize_harness_system(*, raw_system: JsonValue) -> JsonValue:
    system_obj = as_json_object(value=raw_system)
    if system_obj is None:
        return raw_system
    system_copy: JsonObject = dict(system_obj)
    for constitution_key in (
        "debaterConstitution",
        "moderatorConstitution",
        "assistantConstitution",
    ):
        system_copy.setdefault(constitution_key, "")
    return system_copy


def normalize_discussion_harness_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 initial-step, constitution, and contextBudgets fields on harness responses.

    Args:
        payload: Raw decoded JSON payload from GET /v1/discussion-harness.
    Return:
        Payload with explicit ``blindParallel`` booleans, constitution strings, and ``contextBudgets``.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    copied: JsonObject = dict(obj)
    copied.setdefault("contextBudgets", None)
    if "system" in copied:
        copied["system"] = _normalize_harness_system(raw_system=copied.get("system"))
    raw_steps = as_json_array(value=copied.get("initialSteps"))
    if raw_steps is not None:
        normalized_steps: list[JsonValue] = []
        for item in raw_steps:
            step_obj = as_json_object(value=item)
            if step_obj is None:
                normalized_steps.append(item)
                continue
            step_copy = dict(step_obj)
            if not isinstance(step_copy.get("blindParallel"), bool):
                step_copy["blindParallel"] = False
            normalized_steps.append(step_copy)
        copied["initialSteps"] = normalized_steps
    return copied


def _normalize_assistant_payload(*, raw_assistant: JsonValue) -> JsonValue:
    assistant_obj = as_json_object(value=raw_assistant)
    if assistant_obj is None:
        return raw_assistant
    assistant_copy: JsonObject = dict(assistant_obj)
    assistant_copy.setdefault("label", None)
    if assistant_copy.get("attachedSkills") is None:
        empty_assistant_skills: list[JsonValue] = []
        assistant_copy["attachedSkills"] = empty_assistant_skills
    return assistant_copy


def _normalize_session_seat(*, raw_seat: JsonValue) -> JsonValue:
    seat_obj = as_json_object(value=raw_seat)
    if seat_obj is None:
        return raw_seat
    seat_copy: JsonObject = dict(seat_obj)
    seat_copy.setdefault("label", None)
    seat_copy.setdefault("assistantCount", 0)
    seat_copy.setdefault("assistant", None)
    if seat_copy.get("assistant") is not None:
        seat_copy["assistant"] = _normalize_assistant_payload(
            raw_assistant=seat_copy.get("assistant")
        )
    if seat_copy.get("attachedSkills") is None:
        empty_seat_skills: list[JsonValue] = []
        seat_copy["attachedSkills"] = empty_seat_skills
    return seat_copy


def _normalize_session_spec(*, raw_spec: JsonValue) -> JsonValue:
    spec_obj = as_json_object(value=raw_spec)
    if spec_obj is None:
        return raw_spec
    spec_copy: JsonObject = dict(spec_obj)
    if spec_copy.get("contextPreset") is None:
        spec_copy["contextPreset"] = DiscussionContextPresetEnum.STANDARD.value
    raw_participants = as_json_array(value=spec_copy.get("participants"))
    if raw_participants is not None:
        normalized_participants: list[JsonValue] = []
        for item in raw_participants:
            seat_obj = as_json_object(value=item)
            if seat_obj is None:
                normalized_participants.append(item)
                continue
            seat_copy: JsonObject = dict(seat_obj)
            if seat_copy.get("assistant") is not None:
                seat_copy["assistant"] = _normalize_assistant_payload(
                    raw_assistant=seat_copy.get("assistant")
                )
            normalized_participants.append(seat_copy)
        spec_copy["participants"] = normalized_participants
    return spec_copy


def _normalize_session_models(*, raw_models: JsonValue) -> JsonValue:
    """Normalize required and optional (c, d, e) seat entries on a session models payload.

    Args:
        raw_models: Raw JSON value for ``models`` returned by Orchestration.
    Return:
        Normalized JSON object with explicit nullable ``c``, ``d``, ``e`` keys.
    """
    models_obj = as_json_object(value=raw_models)
    if models_obj is None:
        return raw_models
    models_copy: JsonObject = dict(models_obj)
    for role in _OPTIONAL_ROUNDTABLE_SEAT_KEYS:
        models_copy.setdefault(role, None)
    for role in _ALL_DISCUSSION_MODEL_SEAT_KEYS:
        if models_copy.get(role) is not None:
            models_copy[role] = _normalize_session_seat(raw_seat=models_copy.get(role))
    return models_copy


def _normalize_session_step(*, item: JsonValue) -> JsonValue:
    step_obj = as_json_object(value=item)
    if step_obj is None:
        return item
    step_copy: JsonObject = dict(step_obj)
    if not isinstance(step_copy.get("blindParallel"), bool):
        step_copy["blindParallel"] = False
    return step_copy


def _normalize_session_turn(*, item: JsonValue) -> JsonValue:
    turn_obj = as_json_object(value=item)
    if turn_obj is None:
        return item
    turn_copy: JsonObject = dict(turn_obj)
    turn_copy.setdefault("latencyMs", None)
    return turn_copy


def _normalize_applied_persona_entry(*, entry: JsonValue) -> JsonValue:
    obj = as_json_object(value=entry)
    if obj is None:
        return None
    copied: JsonObject = dict(obj)
    if not isinstance(copied.get("instructions"), str):
        copied["instructions"] = ""
    return copied


def _normalize_applied_personas(*, raw_personas: JsonValue) -> JsonObject:
    """Normalize applied persona snapshots across seats a, moderator, b, c, d, and e.

    Args:
        raw_personas: Raw JSON value for ``personas`` returned by Orchestration.
    Return:
        Normalized JSON object preserving all six seat keys explicitly.
    """
    persona_obj = as_json_object(value=raw_personas) or {}
    result: JsonObject = {
        role: _normalize_applied_persona_entry(entry=persona_obj.get(role))
        for role in _ALL_DISCUSSION_MODEL_SEAT_KEYS
    }
    return result


def _normalize_active_step(*, item: JsonValue) -> JsonValue:
    step_obj = as_json_object(value=item)
    if step_obj is None:
        return item
    step_copy: JsonObject = dict(step_obj)
    step_copy.setdefault("participantId", None)
    step_copy.setdefault("phaseId", None)
    return step_copy


def _normalize_intervention_receipt(*, raw_receipt: JsonValue) -> JsonValue:
    """Normalize omitted v0.2 receipt fields on legacy responses without masking invalid values."""
    receipt_obj = as_json_object(value=raw_receipt)
    if receipt_obj is None:
        return raw_receipt
    receipt_copy: JsonObject = dict(receipt_obj)
    receipt_copy.setdefault("kind", None)
    receipt_copy.setdefault("lifecycle", None)
    receipt_copy.setdefault("expectedBoundary", None)
    return receipt_copy


def _normalize_assistant_receipt(*, item: JsonValue) -> JsonValue:
    """Normalize omitted optional fields on assistant receipts without stripping unknown keys."""
    receipt_obj = as_json_object(value=item)
    if receipt_obj is None:
        return item
    receipt_copy: JsonObject = dict(receipt_obj)
    receipt_copy.setdefault("reasonCode", None)
    receipt_copy.setdefault("budgetSettled", False)
    receipt_copy.setdefault("latencyMs", None)
    return receipt_copy


def _normalize_unresolved_question(*, item: JsonValue) -> JsonValue:
    """Normalize omitted nullable fields on unresolved question items without dropping keys."""
    question_obj = as_json_object(value=item)
    if question_obj is None:
        return item
    question_copy: JsonObject = dict(question_obj)
    question_copy.setdefault("reasonCode", None)
    return question_copy


def _normalize_evidence_receipt(*, item: JsonValue) -> JsonValue:
    """Normalize omitted nullable fields on evidence receipts without dropping unknown keys."""
    receipt_obj = as_json_object(value=item)
    if receipt_obj is None:
        return item
    receipt_copy: JsonObject = dict(receipt_obj)
    for optional_key in (
        "issueId",
        "claimId",
        "contentSha256",
        "modelRelation",
        "evaluatedBy",
        "reasonCode",
        "verifiedAtMs",
    ):
        receipt_copy.setdefault(optional_key, None)
    return receipt_copy


def _normalize_outcome_axes(*, raw_outcome: JsonValue) -> JsonValue:
    """Normalize omitted P6 arrays on legacy outcomeAxes objects without masking invalid values."""
    outcome_obj = as_json_object(value=raw_outcome)
    if outcome_obj is None:
        return raw_outcome
    outcome_copy: JsonObject = dict(outcome_obj)
    raw_questions = outcome_copy.get("unresolvedQuestions")
    if raw_questions is None:
        empty_questions: list[JsonValue] = []
        outcome_copy["unresolvedQuestions"] = empty_questions
    elif isinstance(raw_questions, list):
        outcome_copy["unresolvedQuestions"] = [
            _normalize_unresolved_question(item=item) for item in raw_questions
        ]
    raw_evidence = outcome_copy.get("evidenceReceipts")
    if raw_evidence is None:
        empty_evidence: list[JsonValue] = []
        outcome_copy["evidenceReceipts"] = empty_evidence
    elif isinstance(raw_evidence, list):
        outcome_copy["evidenceReceipts"] = [
            _normalize_evidence_receipt(item=item) for item in raw_evidence
        ]
    return outcome_copy


def normalize_discussion_session_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 session fields so legacy DB rows validate strictly.

    Args:
        payload: Raw decoded JSON payload for one DiscussionSessionResponse.
    Return:
        Normalized session JSON object with explicit v2 nullable and default fields.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    copied: JsonObject = dict(obj)
    if "models" in copied:
        copied["models"] = _normalize_session_models(raw_models=copied.get("models"))
    raw_steps = as_json_array(value=copied.get("steps"))
    if raw_steps is not None:
        copied["steps"] = [_normalize_session_step(item=item) for item in raw_steps]
    raw_turns = as_json_array(value=copied.get("turns"))
    if raw_turns is not None:
        copied["turns"] = [_normalize_session_turn(item=item) for item in raw_turns]
    active_step = copied.get("activeStep")
    if active_step is not None:
        active_step = _normalize_active_step(item=active_step)
        copied["activeStep"] = active_step
    raw_active_steps = as_json_array(value=copied.get("activeSteps"))
    if raw_active_steps is None:
        empty_active_steps: list[JsonValue] = []
        copied["activeSteps"] = [active_step] if active_step is not None else empty_active_steps
    else:
        copied["activeSteps"] = [_normalize_active_step(item=item) for item in raw_active_steps]
    copied["personas"] = _normalize_applied_personas(raw_personas=copied.get("personas"))
    for list_key in (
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
    ):
        if copied.get(list_key) is None:
            empty_list: list[JsonValue] = []
            copied[list_key] = empty_list
    raw_assistant_receipts = as_json_array(value=copied.get("assistantReceipts"))
    if raw_assistant_receipts is not None:
        copied["assistantReceipts"] = [
            _normalize_assistant_receipt(item=item) for item in raw_assistant_receipts
        ]
    if copied.get("specRevision") is None:
        copied["specRevision"] = 0
    if copied.get("contextPreset") is None:
        copied["contextPreset"] = DiscussionContextPresetEnum.STANDARD.value
    if not isinstance(copied.get("enableUiMockups"), bool):
        copied["enableUiMockups"] = bool(copied.get("enableUiMockups", False))
    raw_plans = as_json_array(value=copied.get("planHistory"))
    if raw_plans is not None:
        normalized_plans: list[JsonValue] = []
        for plan_entry in raw_plans:
            plan_obj = as_json_object(value=plan_entry)
            if plan_obj is None:
                normalized_plans.append(plan_entry)
                continue
            plan_copy: JsonObject = dict(plan_obj)
            if plan_copy.get("citedPaths") is None:
                empty_paths: list[JsonValue] = []
                plan_copy["citedPaths"] = empty_paths
            if plan_copy.get("launches") is None:
                empty_launches: list[JsonValue] = []
                plan_copy["launches"] = empty_launches
            normalized_plans.append(plan_copy)
        copied["planHistory"] = normalized_plans
    for optional_key in (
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
    ):
        copied.setdefault(optional_key, None)
    if copied.get("spec") is not None:
        copied["spec"] = _normalize_session_spec(raw_spec=copied.get("spec"))
    if copied.get("outcomeAxes") is not None:
        copied["outcomeAxes"] = _normalize_outcome_axes(raw_outcome=copied.get("outcomeAxes"))
    if copied.get("lastInterventionReceipt") is not None:
        copied["lastInterventionReceipt"] = _normalize_intervention_receipt(
            raw_receipt=copied.get("lastInterventionReceipt")
        )
    return copied


def normalize_discussion_list_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional v2 branch summary fields on session list responses.

    Args:
        payload: Raw decoded JSON payload from GET /v1/discussions.
    Return:
        Normalized list payload with explicit branch summary keys.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    copied: JsonObject = dict(obj)
    raw_sessions = as_json_array(value=copied.get("sessions"))
    if raw_sessions is not None:
        normalized_sessions: list[JsonValue] = []
        for item in raw_sessions:
            summary_obj = as_json_object(value=item)
            if summary_obj is None:
                normalized_sessions.append(item)
                continue
            summary_copy: JsonObject = dict(summary_obj)
            if "models" in summary_copy:
                summary_copy["models"] = _normalize_session_models(
                    raw_models=summary_copy.get("models")
                )
            summary_copy.setdefault("parentSessionId", None)
            summary_copy.setdefault("forkedFromTurnSeq", None)
            summary_copy.setdefault("branchLabel", None)
            summary_copy.setdefault("latestCompletion", None)
            summary_copy.setdefault("pendingExtension", None)
            if summary_copy.get("planCount") is None:
                summary_copy["planCount"] = 0
            if summary_copy.get("specRevision") is None:
                summary_copy["specRevision"] = 0
            if summary_copy.get("contextPreset") is None:
                summary_copy["contextPreset"] = DiscussionContextPresetEnum.STANDARD.value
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
            summary_copy.setdefault("currentPhase", None)
            summary_copy.setdefault("pauseReason", None)
            summary_copy.setdefault("protocolId", None)
            normalized_sessions.append(summary_copy)
        copied["sessions"] = normalized_sessions
    return copied


_PACK_SEAT_NULLABLE_FIELDS: tuple[str, ...] = (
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


def _normalize_pack_defaults(*, raw_defaults: JsonValue) -> JsonValue:
    """Normalize omitted optional keys on a DiscussionPackDefaults JSON object.

    Args:
        raw_defaults: Raw JSON value of ``packDefaults`` from Orchestration.
    Return:
        None when absent, normalized JSON object when dict, or raw invalid value for strict rejection.
    """
    if raw_defaults is None:
        return None
    obj = as_json_object(value=raw_defaults)
    if obj is None:
        return raw_defaults
    copied: JsonObject = dict(obj)
    copied.setdefault("moderatorPromptId", None)
    copied.setdefault("maxRounds", None)
    copied.setdefault("enableWebSearch", None)
    copied.setdefault("round1Mode", None)
    return copied


def _normalize_pack_seat_config(*, raw_entry: JsonValue) -> JsonValue:
    """Normalize omitted optional keys inside one DiscussionPackSeatConfig JSON object.

    Args:
        raw_entry: Raw JSON entry inside ``seatConfigs`` from Orchestration.
    Return:
        Normalized JSON object with explicit None/[] for omitted optional fields.
    """
    obj = as_json_object(value=raw_entry)
    if obj is None:
        return raw_entry
    copied: JsonObject = dict(obj)
    for field_name in _PACK_SEAT_NULLABLE_FIELDS:
        copied.setdefault(field_name, None)
    for list_field in ("attachedSkills", "assistantSkills"):
        if list_field not in copied or copied[list_field] is None:
            empty_list: list[JsonValue] = []
            copied[list_field] = empty_list
    return copied


def normalize_discussion_persona_item_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize optional string/seats/pack preset fields on one Orchestration persona item.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaItem.
    Return:
        Normalized persona item JSON object.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    copied: JsonObject = dict(obj)
    if not isinstance(copied.get("description"), str):
        copied["description"] = ""
    if not isinstance(copied.get("instructions"), str):
        copied["instructions"] = ""
    raw_categories = as_json_array(value=copied.get("categories"))
    if raw_categories is None or len(raw_categories) == 0:
        default_categories: list[JsonValue] = ["미분류"]
        copied["categories"] = default_categories
    raw_seats = as_json_object(value=copied.get("seats"))
    if raw_seats is not None:
        seats_copy: JsonObject = dict(raw_seats)
        for seat_key in _OPTIONAL_ROUNDTABLE_SEAT_KEYS:
            seats_copy.setdefault(seat_key, None)
        if "extraDebaters" not in seats_copy or seats_copy["extraDebaters"] is None:
            empty_extra: list[JsonValue] = []
            seats_copy["extraDebaters"] = empty_extra
        copied["seats"] = seats_copy
    else:
        copied.setdefault("seats", None)
    copied.setdefault("defaultProfile", None)
    copied.setdefault("defaultProvider", None)
    copied.setdefault("defaultModel", None)
    copied.setdefault("defaultEffect", None)
    copied["packDefaults"] = _normalize_pack_defaults(raw_defaults=copied.get("packDefaults"))
    raw_seat_configs = copied.get("seatConfigs")
    if "seatConfigs" not in copied or raw_seat_configs is None:
        empty_configs: list[JsonValue] = []
        copied["seatConfigs"] = empty_configs
    else:
        seat_configs_arr = as_json_array(value=raw_seat_configs)
        if seat_configs_arr is not None:
            copied["seatConfigs"] = [
                _normalize_pack_seat_config(raw_entry=entry) for entry in seat_configs_arr
            ]
    return copied


def normalize_discussion_persona_list_payload(*, payload: JsonValue) -> JsonValue:
    """Normalize every persona item returned by GET /v1/discussion-personas.

    Args:
        payload: Raw decoded JSON payload for DiscussionPersonaListResponse.
    Return:
        Normalized persona list JSON object.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    copied: JsonObject = dict(obj)
    raw_personas = as_json_array(value=copied.get("personas"))
    if raw_personas is not None:
        copied["personas"] = [
            normalize_discussion_persona_item_payload(payload=item) for item in raw_personas
        ]
    return copied


async def forward_orchestration_json[SchemaT: StrictSchemaModel](
    *,
    calling: OrchestrationCalling,
    method: str,
    path: str,
    model: type[SchemaT],
    expected_statuses: tuple[int, ...],
    policy: UpstreamExchangePolicy = DISCUSSION_DEFAULT_EXCHANGE_POLICY,
    body: Mapping[str, JsonValue] | None = None,
    params: Mapping[str, str] | None = None,
    normalizer: PayloadNormalizer | None = None,
) -> SchemaT:
    """Forward one JSON operation to Orchestration, normalize if needed, and validate strictly.

    Args:
        calling: Request-scoped Orchestration HTTP caller.
        method: Upstream HTTP method.
        path: Upstream Orchestration relative URL path.
        model: Strict response schema class.
        expected_statuses: HTTP status codes considered valid results.
        policy: Exchange byte and timeout limits.
        body: Optional JSON request body.
        params: Optional query string parameters.
        normalizer: Optional backward-compatible payload normalizer before validation.
    Return:
        Validated Pydantic response schema instance.
    """
    exchange = await calling.execute_json_exchange(
        method=method,
        path=path,
        body=body,
        params=params,
        policy=policy,
    )
    if exchange.status_code not in expected_statuses:
        raise upstream_error_from_exchange(exchange=exchange)
    normalized_payload = (
        normalizer(exchange.payload) if normalizer is not None else exchange.payload
    )
    result = validate_discussion_response_model(model=model, payload=normalized_payload)
    return result
