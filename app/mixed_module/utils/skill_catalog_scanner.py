"""Bounded, symlink-confined local SKILL.md frontmatter scanner."""

import base64
import binascii
import hashlib
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from app.mixed_module.application.inner_dto.mixed_workspace_skills_inner_dto import (
    MixedSkillEntryDto,
)
from app.shared.ingredient_element.gateway.mixed_enums import (
    MixedSkillsCacheBudgetEnum,
    SkillScopeEnum,
)
from app.shared.utils.file_safety import (
    expand_configured_skill_roots,
    read_bounded_utf8_prefix,
    resolve_safe_skill_root_dir,
    skill_root_wildcard_base,
)

MAX_SKILL_FILE_BYTES = 65_536
MAX_SKILL_COUNT = 256
_MAX_SCAN_DEPTH = 3
_SKIPPED_DIRECTORY_NAMES = {".git", "node_modules", "__pycache__", ".venv"}
_BLOCK_SCALAR_MARKERS = {">", ">-", "|", "|-"}


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillScanRootDto:
    """One bounded skill scan root, its origin scope, and safe relative prefix."""

    root_path: Path
    scope: SkillScopeEnum
    relative_prefix: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillScanOutcomeDto:
    """Bounded deterministic skill discovery outcome."""

    skills: tuple[MixedSkillEntryDto, ...]
    truncated: bool


def decode_forge_root_path(*, encoded: str) -> Path:
    """Decode Forge URL-safe unpadded base64 workspace root path strictly.

    Args:
        encoded: URL-safe unpadded base64 path produced by Forge workspace.inventory.
    Return:
        Validated absolute Path without NUL bytes.
    """
    if not encoded or "=" in encoded:
        raise ValueError("Forge root_path_base64 must be non-empty unpadded base64url")
    padding = "=" * (-len(encoded) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(encoded + padding)
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise ValueError("Forge root_path_base64 is not valid UTF-8 base64url") from error
    if "\x00" in decoded or not Path(decoded).is_absolute():
        raise ValueError("Forge root_path_base64 must decode to an absolute path")
    result = Path(decoded)
    return result


def _strip_control_chars(*, value: str) -> str:
    """Normalize whitespace and drop ASCII control characters from parsed metadata.

    Args:
        value: Raw metadata scalar extracted from frontmatter.
    Return:
        Single-line cleaned text free of control bytes.
    """
    cleaned = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in value)
    result = " ".join(cleaned.split())
    return result


def _unquote_scalar(*, raw_value: str) -> str:
    """Remove matching outer single or double YAML quotes if present.

    Args:
        raw_value: Trimmed scalar value text.
    Return:
        Unquoted string value.
    """
    if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
        result = raw_value[1:-1]
        return result
    result = raw_value
    return result


def _extract_frontmatter_lines(*, text: str) -> list[str] | None:
    """Extract only lines strictly inside leading ``---`` YAML frontmatter fences.

    Args:
        text: Prefix UTF-8 text read from SKILL.md.
    Return:
        Frontmatter lines excluding delimiters, or None when invalid/unclosed.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() in {"---", "..."}:
            result = lines[1:index]
            return result
    return None


def _consume_block_scalar(*, lines: list[str], start_index: int) -> tuple[str, int]:
    """Consume indented multi-line YAML block scalar continuation lines.

    Args:
        lines: Frontmatter lines inside delimiters.
        start_index: Line index immediately following the block indicator.
    Return:
        Tuple of collapsed text and next unconsumed line index.
    """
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
    result = " ".join(collected), index
    return result


def _parse_scalar_value(
    *,
    lines: list[str],
    index: int,
    raw_value: str,
) -> tuple[str, int]:
    """Parse either a block scalar or a single-line YAML scalar.

    Args:
        lines: Frontmatter lines inside delimiters.
        index: Current key line index.
        raw_value: Value portion after the first colon.
    Return:
        Tuple of parsed scalar value and next unconsumed line index.
    """
    trimmed = raw_value.strip()
    if trimmed in _BLOCK_SCALAR_MARKERS:
        result = _consume_block_scalar(lines=lines, start_index=index + 1)
        return result
    result = _unquote_scalar(raw_value=trimmed), index + 1
    return result


def _parse_frontmatter_line(
    *,
    lines: list[str],
    index: int,
) -> tuple[str | None, str | None, int]:
    """Parse one top-level frontmatter key/value pair if it is ``name`` or ``description``.

    Args:
        lines: Frontmatter lines inside delimiters.
        index: Line index to inspect.
    Return:
        ``(key, value, next_index)`` where unsupported keys return ``None``.
    """
    line = lines[index]
    if ":" not in line or line.startswith((" ", "\t", "#")):
        result: tuple[str | None, str | None, int] = None, None, index + 1
        return result
    raw_key, _colon, raw_value = line.partition(":")
    key = raw_key.strip()
    if key not in {"name", "description"}:
        result = None, None, index + 1
        return result
    parsed_value, next_index = _parse_scalar_value(
        lines=lines,
        index=index,
        raw_value=raw_value,
    )
    result = key, parsed_value, next_index
    return result


def parse_skill_frontmatter(*, text: str) -> tuple[str, str] | None:
    """Parse ONLY ``name`` and ``description`` from SKILL.md YAML frontmatter.

    Args:
        text: Prefix UTF-8 contents read from SKILL.md (body is ignored).
    Return:
        ``(name, description)`` when a valid non-empty name exists, else None.
    """
    if "\x00" in text:
        return None
    lines = _extract_frontmatter_lines(text=text)
    if lines is None:
        return None
    fields: dict[str, str] = {}
    index = 0
    while index < len(lines):
        key, value, index = _parse_frontmatter_line(lines=lines, index=index)
        if key is not None and value is not None:
            fields[key] = value
    name = _strip_control_chars(value=fields.get("name", ""))[:256]
    if not name:
        return None
    description = _strip_control_chars(value=fields.get("description", ""))[:1024]
    result = name, description
    return result


def _read_bounded_skill_text(*, skill_file: Path, resolved_root: Path) -> str | None:
    """Read at most ``MAX_SKILL_FILE_BYTES`` safely without following symlinks.

    Args:
        skill_file: Candidate SKILL.md path.
        resolved_root: Canonical root directory confining the scan.
    Return:
        UTF-8 text prefix up to 64 KiB, or None if unsafe/unreadable.
    """
    if not _is_confined_regular_path(candidate=skill_file, resolved_root=resolved_root):
        return None
    result = read_bounded_utf8_prefix(
        path=skill_file,
        max_bytes=MAX_SKILL_FILE_BYTES,
        allow_symlinks=False,
        replace_errors=False,
    )
    return result


def _is_confined_regular_path(*, candidate: Path, resolved_root: Path) -> bool:
    """Verify a candidate exists without symlinks and resolves inside ``resolved_root``.

    Args:
        candidate: Directory or file path being inspected.
        resolved_root: Canonical scan root boundary.
    Return:
        True only when non-symlink and confined within ``resolved_root``.
    """
    if candidate.is_symlink():
        result = False
        return result
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        result = False
        return result
    result = resolved.is_relative_to(resolved_root)
    return result


def _safe_relative_id(
    *,
    skill_dir: Path,
    resolved_root: Path,
    relative_prefix: str,
) -> str | None:
    """Build a host-path-free relative POSIX identifier for one skill directory.

    Args:
        skill_dir: Directory containing the SKILL.md file.
        resolved_root: Canonical scan root directory.
        relative_prefix: Safe relative prefix (e.g. ``.agents/skills`` or empty).
    Return:
        Bounded POSIX relative identifier, or None if unsafe.
    """
    try:
        rel_path = skill_dir.resolve(strict=True).relative_to(resolved_root)
    except OSError, ValueError:
        return None
    rel_posix = rel_path.as_posix()
    joined = (
        relative_prefix or resolved_root.name
        if rel_posix == "."
        else f"{relative_prefix}/{rel_posix}"
        if relative_prefix
        else rel_posix
    )
    if not joined or joined.startswith("/") or ".." in Path(joined).parts:
        return None
    result = joined[:512]
    return result


def _resolve_safe_scan_root(*, root_path: Path, parent_bound: Path | None) -> Path | None:
    """Verify a scan root directory exists, is not a symlink, and stays confined.

    Args:
        root_path: Candidate skill directory root.
        parent_bound: Optional parent workspace root that must confine ``root_path``.
    Return:
        Canonical resolved scan root path, or None if missing or unsafe.
    """
    result = resolve_safe_skill_root_dir(root_path=root_path, parent_bound=parent_bound)
    return result


def _workspace_scan_roots(*, workspace_root: Path) -> tuple[SkillScanRootDto, ...]:
    """Resolve safe ``.agents/skills`` and ``.codex/skills`` roots inside a workspace.

    Args:
        workspace_root: Real Forge-resolved workspace root directory.
    Return:
        Existing non-symlink workspace skill scan roots.
    """
    resolved_ws = _resolve_safe_scan_root(root_path=workspace_root, parent_bound=None)
    if resolved_ws is None:
        empty: tuple[SkillScanRootDto, ...] = ()
        return empty
    roots: list[SkillScanRootDto] = []
    for folder_name in (".agents", ".codex"):
        parent_dir = workspace_root / folder_name
        if parent_dir.is_symlink():
            continue
        skills_dir = parent_dir / "skills"
        resolved_skills = _resolve_safe_scan_root(root_path=skills_dir, parent_bound=resolved_ws)
        if resolved_skills is not None:
            roots.append(
                SkillScanRootDto(
                    root_path=resolved_skills,
                    scope=SkillScopeEnum.WORKSPACE,
                    relative_prefix=f"{folder_name}/skills",
                )
            )
    result = tuple(roots)
    return result


def _configured_scan_roots(
    *,
    raw_roots: tuple[str, ...],
    scope: SkillScopeEnum,
) -> tuple[SkillScanRootDto, ...]:
    """Expand and validate configured global or plugin skill root paths.

    Args:
        raw_roots: Configured skill root paths or wildcard patterns from GatewaySettings.
        scope: Scope assigned to skills discovered under these roots.
    Return:
        Existing non-symlink scan roots.
    """
    expanded_roots = expand_configured_skill_roots(raw_roots=raw_roots)
    result = tuple(
        SkillScanRootDto(
            root_path=resolved,
            scope=scope,
            relative_prefix="",
        )
        for resolved in expanded_roots
    )
    return result


def _sorted_subdirectories(*, directory: Path, resolved_root: Path) -> tuple[Path, ...]:
    """List non-symlink confined subdirectories in deterministic lexical order.

    Args:
        directory: Current directory being traversed.
        resolved_root: Canonical root confining traversal.
    Return:
        Sorted confined child directory paths.
    """
    try:
        children = sorted(directory.iterdir(), key=lambda entry: entry.name)
    except OSError:
        empty: tuple[Path, ...] = ()
        return empty
    accepted = [
        child
        for child in children
        if child.name not in _SKIPPED_DIRECTORY_NAMES
        and _is_confined_regular_path(candidate=child, resolved_root=resolved_root)
        and child.is_dir()
    ]
    result = tuple(accepted)
    return result


def _scan_one_root(
    *,
    scan_root: SkillScanRootDto,
    seen_keys: set[tuple[SkillScopeEnum, str]],
    collected: list[MixedSkillEntryDto],
) -> bool:
    """Scan one root up to ``_MAX_SCAN_DEPTH`` and stop once ``MAX_SKILL_COUNT`` overflows.

    Args:
        scan_root: Validated canonical root to scan.
        seen_keys: Deduplication set keyed by ``(scope, name)``.
        collected: Output buffer collecting up to ``MAX_SKILL_COUNT + 1`` entries.
    Return:
        True when discovery overflowed ``MAX_SKILL_COUNT`` and truncated scanning.
    """
    queue: deque[tuple[Path, int]] = deque(((scan_root.root_path, 0),))
    while queue:
        current_dir, depth = queue.popleft()
        entry = _read_skill_entry(current_dir=current_dir, scan_root=scan_root)
        if entry is not None and (entry.scope, entry.name) not in seen_keys:
            seen_keys.add((entry.scope, entry.name))
            collected.append(entry)
            if len(collected) > MAX_SKILL_COUNT:
                truncated = True
                return truncated
        if depth < _MAX_SCAN_DEPTH:
            for child in _sorted_subdirectories(
                directory=current_dir,
                resolved_root=scan_root.root_path,
            ):
                queue.append((child, depth + 1))
    truncated = False
    return truncated


def _read_skill_entry(
    *,
    current_dir: Path,
    scan_root: SkillScanRootDto,
) -> MixedSkillEntryDto | None:
    """Read and parse a confined ``SKILL.md`` in ``current_dir`` when present.

    Args:
        current_dir: Directory potentially containing ``SKILL.md``.
        scan_root: Canonical scan root metadata.
    Return:
        Secret-free skill entry DTO, or None when absent/invalid/unsafe.
    """
    skill_file = current_dir / "SKILL.md"
    raw_text = _read_bounded_skill_text(
        skill_file=skill_file,
        resolved_root=scan_root.root_path,
    )
    if raw_text is None:
        return None
    parsed = parse_skill_frontmatter(text=raw_text)
    if parsed is None:
        return None
    relative_id = _safe_relative_id(
        skill_dir=current_dir,
        resolved_root=scan_root.root_path,
        relative_prefix=scan_root.relative_prefix,
    )
    if relative_id is None:
        return None
    name, description = parsed
    result = MixedSkillEntryDto(
        name=name,
        description=description,
        scope=scan_root.scope,
        relative_id=relative_id,
    )
    return result


def _lstat_token(*, path: Path) -> str:
    """Read a non-following stat fingerprint token for one directory or SKILL.md file.

    Args:
        path: Candidate filesystem path.
    Return:
        Deterministic stat token, or ``"0:0"`` when absent or inaccessible.
    """
    try:
        st = path.lstat()
    except OSError:
        return "0:0"
    result = f"{st.st_mtime_ns}:{st.st_ctime_ns}:{st.st_size}:{st.st_ino}:{st.st_mode}"
    return result


def _resolve_all_scan_roots(
    *,
    workspace_root: Path | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
) -> list[SkillScanRootDto]:
    """Assemble validated workspace, global, and plugin skill scan roots in canonical order.

    Args:
        workspace_root: Optional resolved workspace root path.
        global_skill_roots: Configured global skill root paths.
        plugin_skill_roots: Configured plugin skill root paths.
    Return:
        Ordered list of validated non-symlink SkillScanRootDto roots.
    """
    roots: list[SkillScanRootDto] = []
    if workspace_root is not None:
        roots.extend(_workspace_scan_roots(workspace_root=workspace_root))
    roots.extend(_configured_scan_roots(raw_roots=global_skill_roots, scope=SkillScopeEnum.GLOBAL))
    roots.extend(_configured_scan_roots(raw_roots=plugin_skill_roots, scope=SkillScopeEnum.PLUGIN))
    return roots


def _fingerprint_one_root(
    *,
    scan_root: SkillScanRootDto,
    parts: list[str],
    max_entries: int,
) -> bool:
    """Append bounded symlink-safe directory and SKILL.md stat tokens for one scan root.

    Args:
        scan_root: Validated canonical root directory to inspect.
        parts: Accumulator of deterministic fingerprint lines.
        max_entries: Upper bound on accumulated entries before aborting caching.
    Return:
        True when fingerprinting stayed within ``max_entries``, else False.
    """
    queue: deque[tuple[Path, int]] = deque(((scan_root.root_path, 0),))
    while queue:
        current_dir, depth = queue.popleft()
        if len(parts) + 2 > max_entries:
            return False
        parts.append(f"d:{depth}:{current_dir.name}:{_lstat_token(path=current_dir)}")
        parts.append(f"f:{depth}:{current_dir.name}:{_lstat_token(path=current_dir / 'SKILL.md')}")
        if depth >= _MAX_SCAN_DEPTH:
            continue
        try:
            with os.scandir(current_dir) as it:
                child_dirs = sorted(
                    (
                        entry
                        for entry in it
                        if entry.name not in _SKIPPED_DIRECTORY_NAMES
                        and not entry.is_symlink()
                        and entry.is_dir(follow_symlinks=False)
                    ),
                    key=lambda item: item.name,
                )
        except OSError:
            continue
        for child in child_dirs:
            if len(parts) + len(queue) >= max_entries:
                return False
            queue.append((Path(child.path), depth + 1))
    return True


def compute_skills_catalog_fingerprint(
    *,
    workspace_scope: str,
    workspace_root: Path | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
) -> str | None:
    """Compute a fast bounded SHA-256 mtime/size digest over skill roots without reading files.

    Args:
        workspace_scope: Workspace UUID string or empty string for global/plugin-only requests.
        workspace_root: Resolved non-symlink workspace root path, or None.
        global_skill_roots: Configured global skill roots from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill roots from GatewayRuntimeSettings.
    Return:
        Lowercase 64-character SHA-256 hex digest, or None if the tree exceeds the entry cap.
    """
    max_entries = int(MixedSkillsCacheBudgetEnum.FINGERPRINT_MAX_ENTRIES)
    parts: list[str] = [f"ws_scope:{workspace_scope}"]
    if workspace_root is not None:
        parts.append(f"ws_root:{workspace_root}:{_lstat_token(path=workspace_root)}")
        for folder_name in (".agents", ".codex"):
            parent_dir = workspace_root / folder_name
            parts.append(f"ws_dir:{folder_name}:{_lstat_token(path=parent_dir)}")
            parts.append(f"ws_skills:{folder_name}:{_lstat_token(path=parent_dir / 'skills')}")
    for raw_root in global_skill_roots:
        expanded = Path(raw_root).expanduser()
        parts.append(f"g_cfg:{raw_root}:{_lstat_token(path=expanded)}")
        wildcard_base = skill_root_wildcard_base(raw_root=raw_root)
        if wildcard_base is not None:
            parts.append(f"g_base:{_lstat_token(path=wildcard_base)}")
    for raw_root in plugin_skill_roots:
        expanded = Path(raw_root).expanduser()
        parts.append(f"p_cfg:{raw_root}:{_lstat_token(path=expanded)}")
        wildcard_base = skill_root_wildcard_base(raw_root=raw_root)
        if wildcard_base is not None:
            parts.append(f"p_base:{_lstat_token(path=wildcard_base)}")

    roots = _resolve_all_scan_roots(
        workspace_root=workspace_root,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
    )
    for scan_root in roots:
        if len(parts) >= max_entries:
            return None
        parts.append(
            f"root:{scan_root.scope.value}:{scan_root.relative_prefix}:{scan_root.root_path}"
        )
        if not _fingerprint_one_root(
            scan_root=scan_root,
            parts=parts,
            max_entries=max_entries,
        ):
            return None
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return digest


def scan_skills_catalog(
    *,
    workspace_root: Path | None,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
) -> SkillScanOutcomeDto:
    """Scan workspace, global, and plugin local skill directories safely.

    Args:
        workspace_root: Forge-resolved absolute workspace path, or None.
        global_skill_roots: Configured global user skill roots from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill roots from GatewayRuntimeSettings.
    Return:
        Sorted bounded catalog of secret-free skill metadata entries.
    """
    roots = _resolve_all_scan_roots(
        workspace_root=workspace_root,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
    )
    collected: list[MixedSkillEntryDto] = []
    seen_keys: set[tuple[SkillScopeEnum, str]] = set()
    truncated = False
    for scan_root in roots:
        if _scan_one_root(scan_root=scan_root, seen_keys=seen_keys, collected=collected):
            truncated = True
            break
    limited = collected[:MAX_SKILL_COUNT]
    ordered = tuple(
        sorted(limited, key=lambda item: (item.scope.value, item.name, item.relative_id))
    )
    result = SkillScanOutcomeDto(skills=ordered, truncated=truncated)
    return result
