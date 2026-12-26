"""Bounded symlink-confined SKILL.md scanner, frontmatter reader, and scope helpers."""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import find_console_project_host_path
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionReferenceScopeInputSchema,
    DiscussionReferenceScopeSchema,
)
from app.console.utils.discussion_skill_budget_utils import (
    ResolvedSkillBudgetEntryDto,
    build_resolved_skill_budget_entry,
    enforce_discussion_skill_token_budgets,
)
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionContextPresetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.utils.file_safety import (
    expand_configured_skill_roots,
    extract_frontmatter_lines,
    is_confined_regular_path,
    parse_frontmatter_fields,
    read_bounded_utf8_prefix,
    read_bounded_utf8_text,
    sorted_confined_subdirs,
    strip_control_chars,
)

_FRONTMATTER_PREFIX_MAX_BYTES = 65_536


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


def parse_frontmatter_name(*, text: str) -> str | None:
    """Parse SKILL.md YAML frontmatter ``name`` using the shared file_safety parser.

    Args:
        text: Prefix UTF-8 text read from SKILL.md.
    Return:
        Cleaned non-empty skill name bounded to 256 characters, or None.
    """
    if "\x00" in text:
        return None
    extracted = extract_frontmatter_lines(text=text)
    if extracted is None:
        return None
    frontmatter_lines, _body_lines = extracted
    fields = parse_frontmatter_fields(lines=frontmatter_lines)
    clean_name = strip_control_chars(value=fields.get("name", ""))[:256]
    return clean_name if clean_name else None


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
    for resolved_global in expand_configured_skill_roots(raw_roots=global_skill_roots):
        roots.append(
            _DiscussionSkillScanRootDto(
                root_path=resolved_global,
                scope="global",
                relative_prefix="",
            )
        )
    for resolved_plugin in expand_configured_skill_roots(raw_roots=plugin_skill_roots):
        roots.append(
            _DiscussionSkillScanRootDto(
                root_path=resolved_plugin,
                scope="plugin",
                relative_prefix="",
            )
        )
    return tuple(roots)


def _discover_skill_in_dir(
    *,
    current_dir: Path,
    scan_root: _DiscussionSkillScanRootDto,
) -> _DiscoveredDiscussionSkillDto | None:
    skill_file = current_dir / "SKILL.md"
    if not is_confined_regular_path(candidate=skill_file, resolved_root=scan_root.root_path):
        return None
    prefix_text = read_bounded_utf8_prefix(
        path=skill_file,
        max_bytes=_FRONTMATTER_PREFIX_MAX_BYTES,
        allow_symlinks=False,
        replace_errors=False,
    )
    if prefix_text is None:
        return None
    parsed_name = parse_frontmatter_name(text=prefix_text)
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
                for child in sorted_confined_subdirs(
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
    extracted = extract_frontmatter_lines(text=raw_text)
    trimmed_full = raw_text.strip()
    body_after = "\n".join(extracted[1]).strip() if extracted is not None else ""
    if extracted is None or not body_after or not trimmed_full:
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


def descriptor_from_scope(
    *,
    scope: DiscussionReferenceScopeInputSchema | DiscussionReferenceScopeSchema | None,
    fallback_ws_id: str | None,
    fallback_ws_path: str | None,
) -> _NormalizedScopeDescriptor:
    """Normalize either an input or persisted Discussion reference scope descriptor.

    Args:
        scope: Optional input or persisted reference scope model.
        fallback_ws_id: Fallback workspace ID when scope omits one.
        fallback_ws_path: Fallback workspace path when scope omits one.
    Return:
        Immutable _NormalizedScopeDescriptor.
    """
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
    session: AsyncSession,
    workspace_ids: Sequence[str | None],
) -> dict[str, Path]:
    """Preload registered Console local project paths for any candidate workspace IDs.

    Args:
        session: Request-scoped async Console DB session.
        workspace_ids: Candidate workspace identifiers referenced by room or seats.
    Return:
        Mapping from workspace identifier string to validated local Path.
    """
    resolved: dict[str, Path] = {}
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
