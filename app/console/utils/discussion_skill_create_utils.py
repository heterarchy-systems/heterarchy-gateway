"""Create-time per-seat and room SKILL.md resolution for Console Discussion BFF."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from app.console.schema.discussion.console_discussion_request_schema import (
    CreateDiscussionRequest,
    DiscussionModelsInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.console.utils.discussion_skill_budget_utils import resolve_context_preset
from app.console.utils.discussion_skill_scanner_utils import (
    CreateDiscussionSkillsOutcomeDto,
    _clean_requested_skill_id,
    _NormalizedScopeDescriptor,
    _resolve_scope_requests_sync,
    _ScopeSkillRequestDto,
    descriptor_from_scope,
)
from app.shared.types.base_types import JsonValue


def collect_create_workspace_ids(*, request: CreateDiscussionRequest) -> tuple[str | None, ...]:
    """Collect room and seat workspace IDs referenced by CreateDiscussionRequest."""
    ids: list[str | None] = [
        request.workspace_id,
        request.reference_scope.workspace_id if request.reference_scope is not None else None,
    ]
    if request.participants is not None:
        for seat in request.participants:
            if seat.reference_scope is not None:
                ids.append(seat.reference_scope.workspace_id)
    return tuple(ids)


def _normalize_assistant_skill_ids(*, raw_skills: Sequence[str]) -> tuple[str, ...]:
    """Trim, strip leading ``$``, validate, and deduplicate assistant skill IDs preserving order.

    Args:
        raw_skills: Raw assistant-only attached skill identifiers.
    Return:
        Ordered deduplicated tuple of validated skill identifiers.
    """
    deduped: list[str] = []
    seen: set[str] = set()
    for raw_skill in raw_skills:
        stripped = raw_skill.strip().lstrip("$").strip()
        cleaned = _clean_requested_skill_id(raw_skill_id=stripped)
        if cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    result = tuple(deduped)
    return result


def _iter_active_model_seats(
    *, models: DiscussionModelsInputSchema
) -> tuple[tuple[str, DiscussionSeatSpecInputSchema, bool], ...]:
    """Return active (participant_id, seat, is_moderator) tuples for 3-to-6-seat models.

    Follows the canonical seat-id mapping shared with Orchestration:
    ``moderator -> "moderator"``, ``a -> "seat-1"``, ``b -> "seat-2"``,
    ``c -> "seat-3"``, ``d -> "seat-4"``, ``e -> "seat-5"``.

    Args:
        models: Validated 3-to-6-seat Discussion models configuration.
    Return:
        Ordered tuple of ``(participant_id, seat_spec, is_moderator)`` for every active seat.
    """
    seats: list[tuple[str, DiscussionSeatSpecInputSchema, bool]] = [
        ("moderator", models.moderator, True),
        ("seat-1", models.a, False),
        ("seat-2", models.b, False),
    ]
    for participant_id, optional_seat in (
        ("seat-3", models.c),
        ("seat-4", models.d),
        ("seat-5", models.e),
    ):
        if optional_seat is not None:
            seats.append((participant_id, optional_seat, False))
    result = tuple(seats)
    return result


def _models_have_any_skills(*, models: DiscussionModelsInputSchema | None) -> bool:
    """Return True when any active seat (a..e, moderator) or assistant in models carries attachedSkills.

    Args:
        models: Optional 3-to-6-seat Discussion models configuration.
    Return:
        True when at least one active seat or assistant specifies non-empty attachedSkills.
    """
    if models is None:
        return False
    for _pid, seat, is_moderator in _iter_active_model_seats(models=models):
        if seat.attached_skills:
            return True
        if (
            not is_moderator
            and seat.assistant_count > 0
            and seat.assistant is not None
            and seat.assistant.attached_skills
        ):
            return True
    return False


def _append_triad_model_skill_requests(
    *,
    models: DiscussionModelsInputSchema,
    room_desc: _NormalizedScopeDescriptor,
    scope_requests: list[_ScopeSkillRequestDto],
) -> None:
    """Append scoped seat and assistant skill requests for 3-seat Triad or 4-to-6-seat Roundtable models.

    Args:
        models: Validated 3-to-6-seat Discussion models configuration.
        room_desc: Effective normalized room workspace descriptor.
        scope_requests: Mutable scope request list to append resolved targets into.
    Return:
        None.
    """
    for legacy_pid, legacy_seat, is_moderator in _iter_active_model_seats(models=models):
        if legacy_seat.attached_skills:
            seat_skills = _normalize_assistant_skill_ids(raw_skills=legacy_seat.attached_skills)
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=legacy_pid,
                    requested_skills=seat_skills,
                    workspace_id=room_desc.workspace_id,
                    workspace_path=room_desc.workspace_path,
                    explicit_workspace=False,
                )
            )
        if (
            not is_moderator
            and legacy_seat.assistant_count > 0
            and legacy_seat.assistant is not None
            and legacy_seat.assistant.attached_skills
        ):
            assistant_skills = _normalize_assistant_skill_ids(
                raw_skills=legacy_seat.assistant.attached_skills
            )
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=f"{legacy_pid}:assistant",
                    requested_skills=assistant_skills,
                    workspace_id=room_desc.workspace_id,
                    workspace_path=room_desc.workspace_path,
                    explicit_workspace=False,
                )
            )


def resolve_create_discussion_skills_sync(
    *,
    request: CreateDiscussionRequest,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
    console_project_paths: Mapping[str, Path],
) -> CreateDiscussionSkillsOutcomeDto:
    """Resolve room, per-seat, and per-assistant skills for CreateDiscussionRequest synchronously.

    Args:
        request: Validated CreateDiscussionRequest.
        global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
        console_project_paths: Preloaded Console project paths keyed by workspaceId.
    Return:
        CreateDiscussionSkillsOutcomeDto containing room attachedSkills and skillInstructions.
    """
    room_desc = descriptor_from_scope(
        scope=request.reference_scope,
        fallback_ws_id=request.workspace_id,
        fallback_ws_path=request.workspace_path,
    )
    cleaned_room_skills: list[str] = []
    seen_room: set[str] = set()
    for raw_skill in request.attached_skills:
        cleaned = _clean_requested_skill_id(raw_skill_id=raw_skill)
        if cleaned not in seen_room:
            seen_room.add(cleaned)
            cleaned_room_skills.append(cleaned)

    scope_requests: list[_ScopeSkillRequestDto] = [
        _ScopeSkillRequestDto(
            participant_id=None,
            requested_skills=tuple(cleaned_room_skills),
            workspace_id=room_desc.workspace_id,
            workspace_path=room_desc.workspace_path,
            explicit_workspace=True,
        )
    ]
    if request.participants is not None:
        for seat in request.participants:
            pid = seat.participant_id.strip()
            seat_desc = descriptor_from_scope(
                scope=seat.reference_scope,
                fallback_ws_id=room_desc.workspace_id,
                fallback_ws_path=room_desc.workspace_path,
            )
            seat_skills = tuple(
                _clean_requested_skill_id(raw_skill_id=s) for s in (seat.attached_skills or ())
            )
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=pid,
                    requested_skills=seat_skills,
                    workspace_id=seat_desc.workspace_id,
                    workspace_path=seat_desc.workspace_path,
                    explicit_workspace=True,
                )
            )
            if (
                str(seat.role) != "moderator"
                and seat.assistant_count > 0
                and seat.assistant is not None
                and seat.assistant.attached_skills
            ):
                assistant_skills = _normalize_assistant_skill_ids(
                    raw_skills=seat.assistant.attached_skills
                )
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=f"{pid}:assistant",
                        requested_skills=assistant_skills,
                        workspace_id=seat_desc.workspace_id,
                        workspace_path=seat_desc.workspace_path,
                        explicit_workspace=False,
                    )
                )
    elif request.models is not None:
        _append_triad_model_skill_requests(
            models=request.models,
            room_desc=room_desc,
            scope_requests=scope_requests,
        )

    effective_preset = resolve_context_preset(context_preset=request.context_preset)
    instructions = _resolve_scope_requests_sync(
        scope_requests=scope_requests,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
        console_project_paths=console_project_paths,
        context_preset=effective_preset,
        inherited_skill_count=0,
    )
    room_json: list[JsonValue] = list(cleaned_room_skills)
    return CreateDiscussionSkillsOutcomeDto(
        room_attached_skills=room_json,
        skill_instructions=instructions,
    )
