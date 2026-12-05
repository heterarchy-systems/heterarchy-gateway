"""Catalog-aligned, per-seat, fail-closed SKILL.md resolver for Console Discussion BFF."""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import find_console_project_host_path
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.discussion.console_discussion_handoff_schema import (
    ForkDiscussionRequest,
)
from app.console.schema.discussion.console_discussion_multiparty_schema import (
    DiscussionParticipantSpecInputSchema,
    DiscussionParticipantSpecSchema,
    DiscussionReferenceScopeInputSchema,
    DiscussionReferenceScopeSchema,
)
from app.console.schema.discussion.console_discussion_schema import (
    CreateDiscussionRequest,
    DiscussionModelsInputSchema,
    DiscussionSeatSpecInputSchema,
    DiscussionSessionResponse,
)
from app.console.utils.discussion_skill_budget_utils import (
    ResolvedSkillBudgetEntryDto,
    build_resolved_skill_budget_entry,
    enforce_discussion_skill_token_budgets,
    resolve_context_preset,
)
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionContextPresetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.utils.file_safety import read_bounded_utf8_prefix, read_bounded_utf8_text

_FRONTMATTER_PREFIX_MAX_BYTES = 65_536
_SKIPPED_DIRECTORY_NAMES: tuple[str, ...] = (".git", "node_modules", "__pycache__", ".venv")
_BLOCK_SCALAR_MARKERS: tuple[str, ...] = (">", ">-", "|", "|-")


@dataclass(frozen=True, slots=True, kw_only=True)
class _DiscussionSkillScanRootDto:
    """Validated local scan root with scope label and relative ID prefix."""

    root_path: Path
    scope: str
    relative_prefix: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _DiscoveredDiscussionSkillDto:
    """Catalog-aligned discovered SKILL.md metadata and canonical file location."""

    name: str
    scope: str
    relative_id: str
    subpath_without_prefix: str
    dir_basename: str
    skill_file: Path


@dataclass(frozen=True, slots=True, kw_only=True)
class _NormalizedScopeDescriptor:
    """Normalized workspace and reference scope identity for Fork change detection."""

    workspace_id: str | None
    workspace_path: str | None
    attached_documents: tuple[str, ...]
    alexandria_scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class _ScopeSkillRequestDto:
    """Requested skills bound to either the room (participant_id=None) or one seat."""

    participant_id: str | None
    requested_skills: tuple[str, ...]
    workspace_id: str | None
    workspace_path: str | None
    explicit_workspace: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateDiscussionSkillsOutcomeDto:
    """Validated room skill IDs and resolved skill instruction entries for Create."""

    room_attached_skills: list[JsonValue]
    skill_instructions: list[JsonValue]


@dataclass(frozen=True, slots=True, kw_only=True)
class ForkDiscussionSkillsOutcomeDto:
    """Optional room skill IDs and resolved skill instruction overrides for Fork."""

    room_attached_skills: list[JsonValue] | None
    skill_instructions: list[JsonValue] | None


def _strip_control_chars(*, value: str) -> str:
    cleaned = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in value)
    return " ".join(cleaned.split())


def _unquote_scalar(*, raw_value: str) -> str:
    if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
        return raw_value[1:-1]
    return raw_value


def _extract_frontmatter_and_body(*, text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() in {"---", "..."}:
            body_after = "\n".join(lines[index + 1 :]).strip()
            return (lines[1:index], body_after)
    return None


def _consume_block_scalar(*, lines: list[str], start_index: int) -> tuple[str, int]:
    collected: list[str] = []
    index = start_index
    while index < len(lines):
        candidate = lines[index]
        is_indented = candidate.startswith((" ", "\t"))
        if not is_indented and candidate.strip():
            break
        stripped = candidate.strip()
        if stripped:
            collected.append(stripped)
        index += 1
    return (" ".join(collected), index)


def _parse_frontmatter_name(*, text: str) -> str | None:
    """Parse SKILL.md YAML frontmatter using the exact catalog rules."""
    if "\x00" in text:
        return None
    extracted = _extract_frontmatter_and_body(text=text)
    if extracted is None:
        return None
    lines, _body = extracted
    parsed_name = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        if ":" not in line or line.startswith((" ", "\t", "#")):
            index += 1
            continue
        raw_key, _colon, raw_value = line.partition(":")
        key = raw_key.strip()
        trimmed = raw_value.strip()
        if key not in {"name", "description"}:
            index += 1
            continue
        if trimmed in _BLOCK_SCALAR_MARKERS:
            value, index = _consume_block_scalar(lines=lines, start_index=index + 1)
        else:
            value = _unquote_scalar(raw_value=trimmed)
            index += 1
        if key == "name":
            parsed_name = value
    clean_name = _strip_control_chars(value=parsed_name)[:256]
    return clean_name if clean_name else None


def _is_confined_regular_path(*, candidate: Path, resolved_root: Path) -> bool:
    if candidate.is_symlink():
        return False
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_relative_to(resolved_root)


def _resolve_safe_scan_root(*, root_path: Path, parent_bound: Path | None) -> Path | None:
    if root_path.is_symlink() or not root_path.is_dir():
        return None
    try:
        resolved = root_path.resolve(strict=True)
    except OSError:
        return None
    if parent_bound is not None and not resolved.is_relative_to(parent_bound):
        return None
    return resolved


def _validate_explicit_workspace_path(*, workspace_path: str) -> Path:
    """Validate an explicitly supplied workspacePath fail-closed."""
    cleaned = workspace_path.strip()
    if "\x00" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise console_invalid_error(
            message="InvalidWorkspaceScope: workspacePath contains control characters"
        )
    expanded = Path(cleaned).expanduser()
    if not expanded.is_absolute() or expanded.is_symlink():
        raise console_invalid_error(
            message=f"InvalidWorkspaceScope: workspacePath '{cleaned}' must be an absolute non-symlink directory"
        )
    try:
        resolved = expanded.resolve(strict=True)
    except OSError as error:
        raise console_invalid_error(
            message=f"InvalidWorkspaceScope: workspacePath '{cleaned}' does not exist"
        ) from error
    if not resolved.is_dir():
        raise console_invalid_error(
            message=f"InvalidWorkspaceScope: workspacePath '{cleaned}' is not a directory"
        )
    if is_forbidden_workspace_directory(resolved_dir=resolved):
        raise console_invalid_error(
            message=(
                f"InvalidWorkspaceScope: workspacePath '{cleaned}' targets a forbidden "
                "system, credential, or excluded build directory"
            )
        )
    return resolved


def _resolve_scope_workspace_root(
    *,
    workspace_path: str | None,
    workspace_id: str | None,
    console_project_paths: Mapping[str, Path],
) -> Path | None:
    if workspace_path is not None and workspace_path.strip():
        return _validate_explicit_workspace_path(workspace_path=workspace_path)
    if workspace_id is not None and workspace_id.strip():
        found = console_project_paths.get(workspace_id.strip())
        if found is not None:
            return _resolve_safe_scan_root(root_path=found, parent_bound=None)
    return None


def _build_scan_roots(
    *,
    workspace_root: Path | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
) -> tuple[_DiscussionSkillScanRootDto, ...]:
    roots: list[_DiscussionSkillScanRootDto] = []
    if workspace_root is not None:
        resolved_ws = _resolve_safe_scan_root(root_path=workspace_root, parent_bound=None)
        if resolved_ws is not None:
            for folder_name in (".agents", ".codex"):
                parent_dir = workspace_root / folder_name
                if parent_dir.is_symlink():
                    continue
                skills_dir = parent_dir / "skills"
                resolved_skills = _resolve_safe_scan_root(
                    root_path=skills_dir,
                    parent_bound=resolved_ws,
                )
                if resolved_skills is not None:
                    roots.append(
                        _DiscussionSkillScanRootDto(
                            root_path=resolved_skills,
                            scope="workspace",
                            relative_prefix=f"{folder_name}/skills",
                        )
                    )
    for raw_root in global_skill_roots:
        resolved_global = _resolve_safe_scan_root(
            root_path=Path(raw_root).expanduser(),
            parent_bound=None,
        )
        if resolved_global is not None:
            roots.append(
                _DiscussionSkillScanRootDto(
                    root_path=resolved_global,
                    scope="global",
                    relative_prefix="",
                )
            )
    for raw_root in plugin_skill_roots:
        resolved_plugin = _resolve_safe_scan_root(
            root_path=Path(raw_root).expanduser(),
            parent_bound=None,
        )
        if resolved_plugin is not None:
            roots.append(
                _DiscussionSkillScanRootDto(
                    root_path=resolved_plugin,
                    scope="plugin",
                    relative_prefix="",
                )
            )
    return tuple(roots)


def _sorted_confined_subdirs(*, directory: Path, resolved_root: Path) -> tuple[Path, ...]:
    try:
        children = sorted(directory.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return ()
    accepted = [
        child
        for child in children
        if child.name not in _SKIPPED_DIRECTORY_NAMES
        and _is_confined_regular_path(candidate=child, resolved_root=resolved_root)
        and child.is_dir()
    ]
    return tuple(accepted)


def _discover_skill_in_dir(
    *,
    current_dir: Path,
    scan_root: _DiscussionSkillScanRootDto,
) -> _DiscoveredDiscussionSkillDto | None:
    skill_file = current_dir / "SKILL.md"
    if not _is_confined_regular_path(candidate=skill_file, resolved_root=scan_root.root_path):
        return None
    prefix_text = read_bounded_utf8_prefix(
        path=skill_file,
        max_bytes=_FRONTMATTER_PREFIX_MAX_BYTES,
        allow_symlinks=False,
        replace_errors=False,
    )
    if prefix_text is None:
        return None
    parsed_name = _parse_frontmatter_name(text=prefix_text)
    if parsed_name is None:
        return None
    try:
        resolved_dir = current_dir.resolve(strict=True)
        resolved_file = skill_file.resolve(strict=True)
        rel_path = resolved_dir.relative_to(scan_root.root_path)
    except OSError, ValueError:
        return None
    rel_posix = rel_path.as_posix()
    subpath = scan_root.root_path.name if rel_posix == "." else rel_posix
    joined = (
        scan_root.relative_prefix or scan_root.root_path.name
        if rel_posix == "."
        else f"{scan_root.relative_prefix}/{rel_posix}"
        if scan_root.relative_prefix
        else rel_posix
    )
    if not joined or joined.startswith("/") or ".." in Path(joined).parts:
        return None
    return _DiscoveredDiscussionSkillDto(
        name=parsed_name,
        scope=scan_root.scope,
        relative_id=joined[:512],
        subpath_without_prefix=subpath[:512],
        dir_basename=resolved_dir.name,
        skill_file=resolved_file,
    )


def _scan_scope_skills(
    *,
    workspace_root: Path | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
) -> tuple[_DiscoveredDiscussionSkillDto, ...]:
    """Discover SKILL.md entries using catalog depth, confinement, and root precedence."""
    max_depth = int(DiscussionBudgetEnum.MAX_SKILL_SCAN_DEPTH)
    roots = _build_scan_roots(
        workspace_root=workspace_root,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
    )
    discovered: list[_DiscoveredDiscussionSkillDto] = []
    seen_scope_rel_ids: set[tuple[str, str]] = set()
    for scan_root in roots:
        queue: deque[tuple[Path, int]] = deque(((scan_root.root_path, 0),))
        while queue:
            current_dir, depth = queue.popleft()
            entry = _discover_skill_in_dir(current_dir=current_dir, scan_root=scan_root)
            if entry is not None and (entry.scope, entry.relative_id) not in seen_scope_rel_ids:
                seen_scope_rel_ids.add((entry.scope, entry.relative_id))
                discovered.append(entry)
            if depth < max_depth:
                for child in _sorted_confined_subdirs(
                    directory=current_dir,
                    resolved_root=scan_root.root_path,
                ):
                    queue.append((child, depth + 1))
    return tuple(discovered)


def _dedupe_candidates_by_file(
    *,
    candidates: Sequence[_DiscoveredDiscussionSkillDto],
) -> list[_DiscoveredDiscussionSkillDto]:
    unique: list[_DiscoveredDiscussionSkillDto] = []
    seen_files: set[Path] = set()
    for item in candidates:
        if item.skill_file not in seen_files:
            seen_files.add(item.skill_file)
            unique.append(item)
    return unique


def _clean_requested_skill_id(*, raw_skill_id: str) -> str:
    cleaned = raw_skill_id.strip()
    max_id_chars = int(DiscussionBudgetEnum.MAX_SKILL_ID_CHARS)
    if (
        not cleaned
        or len(cleaned) > max_id_chars
        or "\x00" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
    ):
        raise console_invalid_error(
            message=f"UnresolvedSkillOrPersona: invalid attached skill identifier '{raw_skill_id}'"
        )
    return cleaned


def _select_skill_candidate(
    *,
    preserved_id: str,
    catalog: tuple[_DiscoveredDiscussionSkillDto, ...],
) -> _DiscoveredDiscussionSkillDto:
    lookup_token = preserved_id.lstrip("$").strip()
    if not lookup_token:
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: failed to resolve SKILL.md body for attached skills: "
                f"{preserved_id}"
            )
        )
    exact_matches = _dedupe_candidates_by_file(
        candidates=[item for item in catalog if item.relative_id == lookup_token]
    )
    if len(exact_matches) > 1:
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: ambiguous skill identifier '{preserved_id}' matched "
                f"{len(exact_matches)} distinct SKILL.md files across roots"
            )
        )
    if len(exact_matches) == 1:
        return exact_matches[0]

    folded = lookup_token.casefold()
    alias_matches = _dedupe_candidates_by_file(
        candidates=[
            item
            for item in catalog
            if folded
            in {
                item.relative_id.casefold(),
                item.subpath_without_prefix.casefold(),
                item.dir_basename.casefold(),
                item.name.casefold(),
            }
        ]
    )
    if not alias_matches:
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: failed to resolve SKILL.md body for attached skills: "
                f"{preserved_id}"
            )
        )
    if len(alias_matches) > 1:
        candidate_ids = ", ".join(item.relative_id for item in alias_matches)
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: ambiguous skill alias '{preserved_id}' matched multiple "
                f"catalog skills ({candidate_ids}); specify an exact relativeId"
            )
        )
    return alias_matches[0]


def _read_validated_skill_body(
    *,
    preserved_id: str,
    candidate: _DiscoveredDiscussionSkillDto,
) -> str:
    """Read full SKILL.md content without truncation and validate UTF-8 and frontmatter."""
    raw_text = read_bounded_utf8_text(
        path=candidate.skill_file,
        max_bytes=int(DiscussionBudgetEnum.MAX_SKILL_FILE_READ_BYTES),
        allow_symlinks=False,
        replace_errors=False,
    )
    if raw_text is None:
        if candidate.skill_file.is_file():
            raise console_invalid_error(
                message=(
                    f"SkillLimitExceeded: SKILL.md for '{preserved_id}' exceeds maximum readable "
                    "UTF-8 byte limit or contains invalid UTF-8"
                )
            )
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: failed to resolve SKILL.md body for attached skills: "
                f"{preserved_id}"
            )
        )
    if "\x00" in raw_text:
        raise console_invalid_error(
            message=f"UnresolvedSkillOrPersona: SKILL.md for '{preserved_id}' contains NUL bytes"
        )
    extracted = _extract_frontmatter_and_body(text=raw_text)
    trimmed_full = raw_text.strip()
    if extracted is None or not extracted[1] or not trimmed_full:
        raise console_invalid_error(
            message=(
                f"UnresolvedSkillOrPersona: SKILL.md body for '{preserved_id}' is empty or malformed"
            )
        )
    return trimmed_full


def _resolve_scope_requests_sync(
    *,
    scope_requests: Sequence[_ScopeSkillRequestDto],
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
    console_project_paths: Mapping[str, Path],
    context_preset: DiscussionContextPresetEnum,
    inherited_skill_count: int = 0,
) -> list[JsonValue]:
    """Resolve per-scope (participantId, skillId) instructions off the event loop."""
    max_skills = int(DiscussionBudgetEnum.MAX_ATTACHED_SKILLS)

    catalog_cache: dict[Path | None, tuple[_DiscoveredDiscussionSkillDto, ...]] = {}
    seen_keys: set[tuple[str | None, str]] = set()
    resolved_items: list[JsonValue] = []
    budget_entries: list[ResolvedSkillBudgetEntryDto] = []

    for scope_req in scope_requests:
        if not scope_req.requested_skills and not scope_req.explicit_workspace:
            continue
        workspace_root = _resolve_scope_workspace_root(
            workspace_path=scope_req.workspace_path,
            workspace_id=scope_req.workspace_id,
            console_project_paths=console_project_paths,
        )
        if not scope_req.requested_skills:
            continue
        if workspace_root not in catalog_cache:
            catalog_cache[workspace_root] = _scan_scope_skills(
                workspace_root=workspace_root,
                global_skill_roots=global_skill_roots,
                plugin_skill_roots=plugin_skill_roots,
            )
        scope_catalog = catalog_cache[workspace_root]

        for raw_skill_id in scope_req.requested_skills:
            preserved_id = _clean_requested_skill_id(raw_skill_id=raw_skill_id)
            dedupe_key = (scope_req.participant_id, preserved_id)
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            if inherited_skill_count + len(seen_keys) > max_skills:
                raise console_invalid_error(
                    message=(
                        f"SkillLimitExceeded: Discussion cannot attach more than "
                        f"{max_skills} skill entries"
                    )
                )
            selected = _select_skill_candidate(
                preserved_id=preserved_id,
                catalog=scope_catalog,
            )
            content = _read_validated_skill_body(
                preserved_id=preserved_id,
                candidate=selected,
            )
            budget_entry = build_resolved_skill_budget_entry(
                participant_id=scope_req.participant_id,
                skill_id=preserved_id,
                content=content,
            )
            budget_entries.append(budget_entry)
            entry: JsonObject = {
                "participantId": scope_req.participant_id,
                "id": preserved_id,
                "name": selected.name,
                "content": content,
            }
            resolved_items.append(entry)
    enforce_discussion_skill_token_budgets(
        entries=budget_entries,
        context_preset=context_preset,
    )
    return resolved_items


def _opt_trimmed(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _clean_str_tuple(items: Sequence[str] | None) -> tuple[str, ...]:
    if not items:
        return ()
    return tuple(item.strip() for item in items if item.strip())


def _descriptor_from_input_scope(
    *,
    scope: DiscussionReferenceScopeInputSchema | None,
    fallback_ws_id: str | None,
    fallback_ws_path: str | None,
) -> _NormalizedScopeDescriptor:
    ws_id = _opt_trimmed(scope.workspace_id) if scope is not None else None
    ws_path = _opt_trimmed(scope.workspace_path) if scope is not None else None
    return _NormalizedScopeDescriptor(
        workspace_id=ws_id if ws_id is not None else _opt_trimmed(fallback_ws_id),
        workspace_path=ws_path if ws_path is not None else _opt_trimmed(fallback_ws_path),
        attached_documents=_clean_str_tuple(
            scope.attached_documents if scope is not None else None
        ),
        alexandria_scopes=_clean_str_tuple(scope.alexandria_scopes if scope is not None else None),
    )


def _descriptor_from_persisted_scope(
    *,
    scope: DiscussionReferenceScopeSchema | None,
    fallback_ws_id: str | None,
    fallback_ws_path: str | None,
) -> _NormalizedScopeDescriptor:
    ws_id = _opt_trimmed(scope.workspace_id) if scope is not None else None
    ws_path = _opt_trimmed(scope.workspace_path) if scope is not None else None
    return _NormalizedScopeDescriptor(
        workspace_id=ws_id if ws_id is not None else _opt_trimmed(fallback_ws_id),
        workspace_path=ws_path if ws_path is not None else _opt_trimmed(fallback_ws_path),
        attached_documents=_clean_str_tuple(
            scope.attached_documents if scope is not None else None
        ),
        alexandria_scopes=_clean_str_tuple(scope.alexandria_scopes if scope is not None else None),
    )


async def preload_console_project_paths(
    *,
    session: AsyncSession | None,
    workspace_ids: Sequence[str | None],
) -> dict[str, Path]:
    """Preload registered Console local project paths for any candidate workspace IDs.

    Args:
        session: Optional request-scoped async Console DB session.
        workspace_ids: Candidate workspace identifiers referenced by room or seats.
    Return:
        Mapping from workspace identifier string to validated local Path.
    """
    resolved: dict[str, Path] = {}
    if session is None:
        return resolved
    seen: set[str] = set()
    for raw_id in workspace_ids:
        cleaned = _opt_trimmed(raw_id)
        if cleaned is None or cleaned in seen:
            continue
        seen.add(cleaned)
        host_path = await find_console_project_host_path(session=session, project_id=cleaned)
        if host_path is not None:
            resolved[cleaned] = host_path
    return resolved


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
        parent_seat_set = set(parent_seat.attached_skills) if parent_seat is not None else set()
        parent_asst_set = (
            set(parent_seat.assistant.attached_skills)
            if parent_seat is not None
            and parent_seat.assistant_count > 0
            and parent_seat.assistant is not None
            else set()
        )
        for target_pid, requested_tuple, parent_set in (
            (pid, seat_skills, parent_seat_set),
            (f"{pid}:assistant", asst_skills, parent_asst_set),
        ):
            if not requested_tuple:
                continue
            if parent_seat is None or room_scope_changed:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=target_pid,
                        requested_skills=requested_tuple,
                        workspace_id=effective_room_desc.workspace_id,
                        workspace_path=effective_room_desc.workspace_path,
                        explicit_workspace=False,
                    )
                )
            else:
                newly_added = tuple(s for s in requested_tuple if s not in parent_set)
                inherited_count += sum(1 for s in requested_tuple if s in parent_set)
                if newly_added:
                    scope_requests.append(
                        _ScopeSkillRequestDto(
                            participant_id=target_pid,
                            requested_skills=newly_added,
                            workspace_id=effective_room_desc.workspace_id,
                            workspace_path=effective_room_desc.workspace_path,
                            explicit_workspace=False,
                        )
                    )
    result = (scope_requests, inherited_count)
    return result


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
    room_desc = _descriptor_from_input_scope(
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
            seat_desc = _descriptor_from_input_scope(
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


def fork_requires_skill_or_scope_check(*, request: ForkDiscussionRequest) -> bool:
    """Return True when ForkDiscussionRequest modifies skills, workspace/scope, or roster."""
    result = (
        request.attached_skills is not None
        or request.reference_scope is not None
        or request.workspace_path is not None
        or request.workspace_id is not None
        or request.participants is not None
        or _models_have_any_skills(models=request.models)
    )
    return result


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
        _opt_trimmed(request.workspace_path)
        if request.workspace_path is not None
        else (
            _opt_trimmed(request.reference_scope.workspace_path)
            if request.reference_scope is not None
            else parent_room_desc.workspace_path
        )
    )
    explicit_ws_id = (
        _opt_trimmed(request.workspace_id)
        if request.workspace_id is not None
        else (
            _opt_trimmed(request.reference_scope.workspace_id)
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
            parent_seat_has_own_ws = parent_seat.reference_scope is not None and (
                _opt_trimmed(parent_seat.reference_scope.workspace_path) is not None
                or _opt_trimmed(parent_seat.reference_scope.workspace_id) is not None
            )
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
        seat_desc = _descriptor_from_input_scope(
            scope=seat.reference_scope,
            fallback_ws_id=effective_room_desc.workspace_id,
            fallback_ws_path=effective_room_desc.workspace_path,
        )
        deduped_seat_skills: list[str] = []
        seen_seat: set[str] = set()
        for raw_skill in seat.attached_skills or ():
            cleaned = _clean_requested_skill_id(raw_skill_id=raw_skill)
            if cleaned not in seen_seat:
                seen_seat.add(cleaned)
                deduped_seat_skills.append(cleaned)
        deduped_assistant_skills: tuple[str, ...] = (
            _normalize_assistant_skill_ids(raw_skills=seat.assistant.attached_skills)
            if str(seat.role) != "moderator"
            and seat.assistant_count > 0
            and seat.assistant is not None
            and seat.assistant.attached_skills
            else ()
        )

        seat_explicit_ws = seat.reference_scope is not None and (
            _opt_trimmed(seat.reference_scope.workspace_path) is not None
            or _opt_trimmed(seat.reference_scope.workspace_id) is not None
        )
        parent_seat = parent_by_id.get(pid)
        if parent_seat is None:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=pid,
                    requested_skills=tuple(deduped_seat_skills),
                    workspace_id=seat_desc.workspace_id,
                    workspace_path=seat_desc.workspace_path,
                    explicit_workspace=seat_explicit_ws,
                )
            )
            if deduped_assistant_skills:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=f"{pid}:assistant",
                        requested_skills=deduped_assistant_skills,
                        workspace_id=seat_desc.workspace_id,
                        workspace_path=seat_desc.workspace_path,
                        explicit_workspace=False,
                    )
                )
            continue

        parent_seat_desc = _descriptor_from_persisted_scope(
            scope=parent_seat.reference_scope,
            fallback_ws_id=parent_room_desc.workspace_id,
            fallback_ws_path=parent_room_desc.workspace_path,
        )
        parent_skill_set = set(parent_seat.attached_skills)
        parent_assistant_set = (
            set(parent_seat.assistant.attached_skills)
            if parent_seat.assistant_count > 0 and parent_seat.assistant is not None
            else set()
        )
        if seat_desc != parent_seat_desc:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=pid,
                    requested_skills=tuple(deduped_seat_skills),
                    workspace_id=seat_desc.workspace_id,
                    workspace_path=seat_desc.workspace_path,
                    explicit_workspace=seat_explicit_ws,
                )
            )
            if deduped_assistant_skills:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=f"{pid}:assistant",
                        requested_skills=deduped_assistant_skills,
                        workspace_id=seat_desc.workspace_id,
                        workspace_path=seat_desc.workspace_path,
                        explicit_workspace=False,
                    )
                )
        else:
            newly_added = tuple(s for s in deduped_seat_skills if s not in parent_skill_set)
            inherited_count += sum(1 for s in deduped_seat_skills if s in parent_skill_set)
            if newly_added or seat_explicit_ws:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=pid,
                        requested_skills=newly_added,
                        workspace_id=seat_desc.workspace_id,
                        workspace_path=seat_desc.workspace_path,
                        explicit_workspace=seat_explicit_ws,
                    )
                )
            newly_added_asst = tuple(
                s for s in deduped_assistant_skills if s not in parent_assistant_set
            )
            inherited_count += sum(1 for s in deduped_assistant_skills if s in parent_assistant_set)
            if newly_added_asst:
                scope_requests.append(
                    _ScopeSkillRequestDto(
                        participant_id=f"{pid}:assistant",
                        requested_skills=newly_added_asst,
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
        _descriptor_from_persisted_scope(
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
        cleaned_room: list[str] = []
        seen_r: set[str] = set()
        for raw_skill in request.attached_skills:
            cleaned = _clean_requested_skill_id(raw_skill_id=raw_skill)
            if cleaned not in seen_r:
                seen_r.add(cleaned)
                cleaned_room.append(cleaned)
        effective_room_skills = tuple(cleaned_room)
        room_attached_override = list(cleaned_room)
    else:
        effective_room_skills = parent_room_skills

    inherited_count = 0
    scope_requests: list[_ScopeSkillRequestDto] = []
    if parent is None or room_scope_changed:
        if effective_room_skills:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=None,
                    requested_skills=effective_room_skills,
                    workspace_id=effective_room_desc.workspace_id,
                    workspace_path=effective_room_desc.workspace_path,
                    explicit_workspace=True,
                )
            )
    else:
        parent_room_set = set(parent_room_skills)
        newly_added_room = tuple(s for s in effective_room_skills if s not in parent_room_set)
        inherited_count += sum(1 for s in effective_room_skills if s in parent_room_set)
        if newly_added_room:
            scope_requests.append(
                _ScopeSkillRequestDto(
                    participant_id=None,
                    requested_skills=newly_added_room,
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
