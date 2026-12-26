"""Request validation and serialization helpers for Console Discussion Arena BFF."""

from collections.abc import Sequence
from urllib.parse import quote

from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_invalid_error,
)
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionParticipantSpecInputSchema,
    ParticipantModelSwapInputSchema,
)
from app.console.schema.discussion.console_discussion_persona_schema import (
    UpsertModeratorSystemPromptRequest,
)
from app.console.schema.discussion.console_discussion_request_schema import (
    DiscussionModelsInputSchema,
    DiscussionSeatAssistantInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    BuiltinModeratorPromptIdEnum,
    DiscussionBudgetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.utils.model_policy import is_retired_model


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
                    "(GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, and Gemini 4 Argon are retired)"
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
                    "(GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, and Gemini 4 Argon are retired)"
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
