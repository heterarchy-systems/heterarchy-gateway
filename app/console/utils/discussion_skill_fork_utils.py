"""Fork-time skill inheritance and scope re-resolution for Console Discussion BFF."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.discussion.console_discussion_handoff_schema import (
    ForkDiscussionRequest,
)
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionParticipantSpecInputSchema,
    DiscussionParticipantSpecSchema,
    DiscussionReferenceScopeInputSchema,
    DiscussionReferenceScopeSchema,
)
from app.console.schema.discussion.console_discussion_request_schema import (
    DiscussionModelsInputSchema,
)
from app.console.schema.discussion.console_discussion_schema import DiscussionSessionResponse
from app.console.utils.discussion_skill_budget_utils import resolve_context_preset
from app.console.utils.discussion_skill_create_utils import (
    _iter_active_model_seats,
    _models_have_any_skills,
    _normalize_assistant_skill_ids,
)
from app.console.utils.discussion_skill_scanner_utils import (
    ForkDiscussionSkillsOutcomeDto,
    _clean_requested_skill_id,
    _clean_str_tuple,
    _NormalizedScopeDescriptor,
    _resolve_scope_requests_sync,
    _ScopeSkillRequestDto,
    _validate_explicit_workspace_path,
    descriptor_from_scope,
)
from app.console.utils.json_field_utils import optional_non_empty_str
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.base_types import JsonValue


def collect_fork_workspace_ids(
    *,
    request: ForkDiscussionRequest,
    parent: DiscussionSessionResponse | None,
) -> tuple[str | None, ...]:
    """Collect room and seat workspace IDs referenced by ForkDiscussionRequest and parent."""
    ids: list[str | None] = [
        request.workspace_id,
        request.reference_scope.workspace_id if request.reference_scope is not None else None,
    ]
    if request.participants is not None:
        for seat in request.participants:
            if seat.reference_scope is not None:
                ids.append(seat.reference_scope.workspace_id)
    if parent is not None:
        ids.append(parent.workspace_id)
        if parent.spec is not None:
            if parent.spec.reference_scope is not None:
                ids.append(parent.spec.reference_scope.workspace_id)
            for seat in parent.spec.participants:
                if seat.reference_scope is not None:
                    ids.append(seat.reference_scope.workspace_id)
    return tuple(ids)


def _build_models_fork_requests(
    *,
    requested_models: DiscussionModelsInputSchema,
    parent_participants: Sequence[DiscussionParticipantSpecSchema],
    effective_room_desc: _NormalizedScopeDescriptor,
    room_scope_changed: bool,
) -> tuple[list[_ScopeSkillRequestDto], int]:
    """Compare 3-to-6-seat models seat/assistant skills against parent seats during Fork.

    Args:
        requested_models: Three-to-six-seat models override supplied on Fork.
        parent_participants: Persisted parent session participants when available.
        effective_room_desc: Effective room scope descriptor for the forked branch.
        room_scope_changed: True when room scope changed or parent session was unavailable.
    Return:
        Tuple of (changed skill scope requests, count of inherited unchanged skills).
    """
    parent_by_id: dict[str, DiscussionParticipantSpecSchema] = {
        seat.participant_id: seat for seat in parent_participants
    }
    scope_requests: list[_ScopeSkillRequestDto] = []
    inherited_count = 0
    for pid, seat, is_moderator in _iter_active_model_seats(models=requested_models):
        seat_skills = (
            _normalize_assistant_skill_ids(raw_skills=seat.attached_skills)
            if seat.attached_skills
            else ()
        )
        asst_skills: tuple[str, ...] = (
            _normalize_assistant_skill_ids(raw_skills=seat.assistant.attached_skills)
            if not is_moderator
            and seat.assistant_count > 0
            and seat.assistant is not None
            and seat.assistant.attached_skills
            else ()
        )
        parent_seat = parent_by_id.get(pid)
        inherited_seat: tuple[str, ...] = ()
        inherited_assistant: tuple[str, ...] = ()
        if parent_seat is not None and not room_scope_changed:
            inherited_seat = tuple(parent_seat.attached_skills)
            if parent_seat.assistant_count > 0 and parent_seat.assistant is not None:
                inherited_assistant = tuple(parent_seat.assistant.attached_skills)
        for target_pid, requested, inherited in (
            (pid, seat_skills, inherited_seat),
            (f"{pid}:assistant", asst_skills, inherited_assistant),
        ):
            new_skills = tuple(s for s in requested if s not in inherited)
            inherited_count += len(requested) - len(new_skills)
            if new_skills:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=target_pid,
                        requested_skills=new_skills,
                        workspace_id=effective_room_desc.workspace_id,
                        workspace_path=effective_room_desc.workspace_path,
                        explicit_workspace=False,
                    )
                )
    result = (scope_requests, inherited_count)
    return result


class _ForkSkillScopePresence(StrictSchemaModel):
    """Required-field flags indicating whether a Fork modifies skills, scope, or roster."""

    attached_skills_set: bool
    reference_scope_set: bool
    workspace_path_set: bool
    workspace_id_set: bool
    participants_set: bool
    models_have_skills: bool


_UNCHANGED_FORK_SKILL_SCOPE = _ForkSkillScopePresence(
    attached_skills_set=False,
    reference_scope_set=False,
    workspace_path_set=False,
    workspace_id_set=False,
    participants_set=False,
    models_have_skills=False,
)


def fork_requires_skill_or_scope_check(*, request: ForkDiscussionRequest) -> bool:
    """Return True when ForkDiscussionRequest modifies skills, workspace/scope, or roster."""
    observed = _ForkSkillScopePresence(
        attached_skills_set=request.attached_skills is not None,
        reference_scope_set=request.reference_scope is not None,
        workspace_path_set=request.workspace_path is not None,
        workspace_id_set=request.workspace_id is not None,
        participants_set=request.participants is not None,
        models_have_skills=_models_have_any_skills(models=request.models),
    )
    return observed != _UNCHANGED_FORK_SKILL_SCOPE


def _compute_effective_fork_room_descriptor(
    *,
    request: ForkDiscussionRequest,
    parent_room_desc: _NormalizedScopeDescriptor,
) -> tuple[_NormalizedScopeDescriptor, bool]:
    has_room_scope_override = (
        request.reference_scope is not None
        or request.workspace_path is not None
        or request.workspace_id is not None
    )
    if not has_room_scope_override:
        return (parent_room_desc, False)
    explicit_ws_path = (
        optional_non_empty_str(request.workspace_path)
        if request.workspace_path is not None
        else (
            optional_non_empty_str(request.reference_scope.workspace_path)
            if request.reference_scope is not None
            else parent_room_desc.workspace_path
        )
    )
    explicit_ws_id = (
        optional_non_empty_str(request.workspace_id)
        if request.workspace_id is not None
        else (
            optional_non_empty_str(request.reference_scope.workspace_id)
            if request.reference_scope is not None
            else parent_room_desc.workspace_id
        )
    )
    new_desc = _NormalizedScopeDescriptor(
        workspace_id=explicit_ws_id,
        workspace_path=explicit_ws_path,
        attached_documents=(
            _clean_str_tuple(request.reference_scope.attached_documents)
            if request.reference_scope is not None
            and request.reference_scope.attached_documents is not None
            else parent_room_desc.attached_documents
        ),
        alexandria_scopes=(
            _clean_str_tuple(request.reference_scope.alexandria_scopes)
            if request.reference_scope is not None
            and request.reference_scope.alexandria_scopes is not None
            else parent_room_desc.alexandria_scopes
        ),
    )
    return (new_desc, new_desc != parent_room_desc)


def _names_own_workspace(
    *, scope: DiscussionReferenceScopeInputSchema | DiscussionReferenceScopeSchema | None
) -> bool:
    """Tell whether a seat scope selects a workspace instead of inheriting the room's."""
    return scope is not None and (
        optional_non_empty_str(scope.workspace_path) is not None
        or optional_non_empty_str(scope.workspace_id) is not None
    )


def _dedupe_requested_skills(*, raw_skills: Sequence[str]) -> tuple[str, ...]:
    """Clean requested skill identifiers and keep the first occurrence of each."""
    return tuple(dict.fromkeys(_clean_requested_skill_id(raw_skill_id=raw) for raw in raw_skills))


def _build_seat_fork_requests(
    *,
    requested_participants: Sequence[DiscussionParticipantSpecInputSchema] | None,
    parent_participants: Sequence[DiscussionParticipantSpecSchema],
    parent_room_desc: _NormalizedScopeDescriptor,
    effective_room_desc: _NormalizedScopeDescriptor,
    room_scope_changed: bool,
) -> tuple[list[_ScopeSkillRequestDto], int]:
    """Compare requested vs parent seat scopes; return changed seat skill requests + inherited count."""
    parent_by_id: dict[str, DiscussionParticipantSpecSchema] = {
        seat.participant_id: seat for seat in parent_participants
    }
    scope_requests: list[_ScopeSkillRequestDto] = []
    inherited_count = 0

    if requested_participants is None:
        for parent_seat in parent_participants:
            parent_seat_skills = tuple(dict.fromkeys(parent_seat.attached_skills))
            parent_assistant_skills = (
                tuple(dict.fromkeys(parent_seat.assistant.attached_skills))
                if parent_seat.assistant_count > 0 and parent_seat.assistant is not None
                else ()
            )
            parent_seat_has_own_ws = _names_own_workspace(scope=parent_seat.reference_scope)
            for target_pid, skill_tuple in (
                (parent_seat.participant_id, parent_seat_skills),
                (f"{parent_seat.participant_id}:assistant", parent_assistant_skills),
            ):
                if not skill_tuple:
                    continue
                if room_scope_changed and not parent_seat_has_own_ws:
                    scope_requests.append(
                        _ScopeSkillRequestDto(
                            participant_id=target_pid,
                            requested_skills=skill_tuple,
                            workspace_id=effective_room_desc.workspace_id,
                            workspace_path=effective_room_desc.workspace_path,
                            explicit_workspace=True,
                        )
                    )
                else:
                    inherited_count += len(skill_tuple)
        return (scope_requests, inherited_count)

    for seat in requested_participants:
        pid = seat.participant_id.strip()
        seat_desc = descriptor_from_scope(
            scope=seat.reference_scope,
            fallback_ws_id=effective_room_desc.workspace_id,
            fallback_ws_path=effective_room_desc.workspace_path,
        )
        seat_skills = _dedupe_requested_skills(raw_skills=seat.attached_skills or ())
        assistant_skills: tuple[str, ...] = (
            _normalize_assistant_skill_ids(raw_skills=seat.assistant.attached_skills)
            if str(seat.role) != "moderator"
            and seat.assistant_count > 0
            and seat.assistant is not None
            and seat.assistant.attached_skills
            else ()
        )
        # Skills are inherited only from a parent seat with the same resolved scope.
        parent_seat = parent_by_id.get(pid)
        scope_changed = parent_seat is None or seat_desc != descriptor_from_scope(
            scope=parent_seat.reference_scope,
            fallback_ws_id=parent_room_desc.workspace_id,
            fallback_ws_path=parent_room_desc.workspace_path,
        )
        inherited_seat: tuple[str, ...] = ()
        inherited_assistant: tuple[str, ...] = ()
        if parent_seat is not None and not scope_changed:
            inherited_seat = tuple(parent_seat.attached_skills)
            if parent_seat.assistant_count > 0 and parent_seat.assistant is not None:
                inherited_assistant = tuple(parent_seat.assistant.attached_skills)
        new_seat_skills = tuple(s for s in seat_skills if s not in inherited_seat)
        new_assistant_skills = tuple(s for s in assistant_skills if s not in inherited_assistant)
        inherited_count += len(seat_skills) - len(new_seat_skills)
        inherited_count += len(assistant_skills) - len(new_assistant_skills)

        seat_explicit_ws = _names_own_workspace(scope=seat.reference_scope)
        if scope_changed or new_seat_skills or seat_explicit_ws:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=pid,
                    requested_skills=new_seat_skills,
                    workspace_id=seat_desc.workspace_id,
                    workspace_path=seat_desc.workspace_path,
                    explicit_workspace=seat_explicit_ws,
                )
            )
        if new_assistant_skills:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=f"{pid}:assistant",
                    requested_skills=new_assistant_skills,
                    workspace_id=seat_desc.workspace_id,
                    workspace_path=seat_desc.workspace_path,
                    explicit_workspace=False,
                )
            )
    return (scope_requests, inherited_count)


def resolve_fork_discussion_skills_sync(
    *,
    request: ForkDiscussionRequest,
    parent: DiscussionSessionResponse | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
    console_project_paths: Mapping[str, Path],
) -> ForkDiscussionSkillsOutcomeDto:
    """Resolve only changed/added Fork skills while preserving unchanged frozen parent skills.

    Args:
        request: Validated ForkDiscussionRequest.
        parent: Optional parent DiscussionSessionResponse loaded via read-only GET.
        global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
        console_project_paths: Preloaded Console project paths keyed by workspaceId.
    Return:
        ForkDiscussionSkillsOutcomeDto with optional attachedSkills and skillInstructions overrides.
    """
    if not fork_requires_skill_or_scope_check(request=request):
        return ForkDiscussionSkillsOutcomeDto(
            room_attached_skills=None,
            skill_instructions=None,
        )

    parent_room_desc = (
        descriptor_from_scope(
            scope=parent.spec.reference_scope if parent.spec is not None else None,
            fallback_ws_id=parent.workspace_id,
            fallback_ws_path=parent.workspace_path,
        )
        if parent is not None
        else _NormalizedScopeDescriptor(
            workspace_id=None,
            workspace_path=None,
            attached_documents=(),
            alexandria_scopes=(),
        )
    )
    effective_room_desc, room_scope_changed = _compute_effective_fork_room_descriptor(
        request=request,
        parent_room_desc=parent_room_desc,
    )
    if request.workspace_path is not None and request.workspace_path.strip():
        _validate_explicit_workspace_path(workspace_path=request.workspace_path)
    if (
        request.reference_scope is not None
        and request.reference_scope.workspace_path is not None
        and request.reference_scope.workspace_path.strip()
    ):
        _validate_explicit_workspace_path(workspace_path=request.reference_scope.workspace_path)

    parent_room_skills: tuple[str, ...] = (
        tuple(dict.fromkeys(parent.attached_skills)) if parent is not None else ()
    )
    room_attached_override: list[JsonValue] | None = None
    if request.attached_skills is not None:
        effective_room_skills = _dedupe_requested_skills(raw_skills=request.attached_skills)
        room_attached_override = list(effective_room_skills)
    else:
        effective_room_skills = parent_room_skills

    inheritable_room_skills = () if parent is None or room_scope_changed else parent_room_skills
    new_room_skills = tuple(s for s in effective_room_skills if s not in inheritable_room_skills)
    inherited_count = len(effective_room_skills) - len(new_room_skills)
    scope_requests: list[_ScopeSkillRequestDto] = []
    if new_room_skills:
        scope_requests.append(
            _ScopeSkillRequestDto(
                participant_id=None,
                requested_skills=new_room_skills,
                workspace_id=effective_room_desc.workspace_id,
                workspace_path=effective_room_desc.workspace_path,
                explicit_workspace=True,
            )
        )

    parent_participants: Sequence[DiscussionParticipantSpecSchema] = (
        parent.spec.participants if parent is not None and parent.spec is not None else ()
    )
    if request.participants is None and request.models is not None:
        seat_requests, seat_inherited = _build_models_fork_requests(
            requested_models=request.models,
            parent_participants=parent_participants,
            effective_room_desc=effective_room_desc,
            room_scope_changed=(parent is None or room_scope_changed),
        )
    else:
        seat_requests, seat_inherited = _build_seat_fork_requests(
            requested_participants=request.participants,
            parent_participants=parent_participants,
            parent_room_desc=parent_room_desc,
            effective_room_desc=effective_room_desc,
            room_scope_changed=(parent is None or room_scope_changed),
        )
    scope_requests.extend(seat_requests)
    inherited_count += seat_inherited

    max_skills = int(DiscussionBudgetEnum.MAX_ATTACHED_SKILLS)
    if inherited_count > max_skills:
        raise console_invalid_error(
            message=f"SkillLimitExceeded: Discussion cannot attach more than {max_skills} skill entries"
        )

    effective_preset = resolve_context_preset(
        context_preset=(
            request.context_preset
            if request.context_preset is not None
            else (parent.context_preset if parent is not None else None)
        )
    )
    resolved_instructions = _resolve_scope_requests_sync(
        scope_requests=scope_requests,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
        console_project_paths=console_project_paths,
        context_preset=effective_preset,
        inherited_skill_count=inherited_count,
    )

    if resolved_instructions:
        skill_instructions_override: list[JsonValue] | None = resolved_instructions
    elif inherited_count == 0 and (
        request.attached_skills is not None
        or room_scope_changed
        or request.participants is not None
        or _models_have_any_skills(models=request.models)
    ):
        skill_instructions_override = []
    else:
        skill_instructions_override = None

    return ForkDiscussionSkillsOutcomeDto(
        room_attached_skills=room_attached_override,
        skill_instructions=skill_instructions_override,
    )
