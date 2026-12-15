"""Symlink-aware, byte-bounded filesystem reading helpers."""

import os
import stat
from pathlib import Path


def _open_regular_fd(
    *,
    path: Path,
    max_bytes: int | None,
    allow_symlinks: bool,
) -> tuple[int, int] | None:
    """Open a regular file descriptor safely and enforce optional byte limits.

    Args:
        path: Candidate regular file path.
        max_bytes: Optional maximum file size in bytes.
        allow_symlinks: Whether symbolic links may be followed on open.
    Return:
        Tuple of ``(file_descriptor, file_size_bytes)``, or None when unsafe/unreadable.
    """
    flags = os.O_RDONLY if allow_symlinks else (os.O_RDONLY | os.O_NOFOLLOW)
    try:
        file_descriptor = os.open(path, flags)
    except OSError:
        result = None
        return result
    try:
        file_stat = os.fstat(file_descriptor)
    except OSError:
        os.close(file_descriptor)
        result = None
        return result
    too_large = max_bytes is not None and file_stat.st_size > max_bytes
    if not stat.S_ISREG(file_stat.st_mode) or too_large:
        os.close(file_descriptor)
        result = None
        return result
    result = file_descriptor, max(0, file_stat.st_size)
    return result


def is_non_symlink_directory(*, path: Path) -> bool:
    """Return whether ``path`` exists as a directory and is not a symbolic link.

    Args:
        path: Candidate filesystem directory path to inspect.
    Return:
        True when ``path`` exists as a real non-symlink directory, else False.
    """
    try:
        dir_stat = path.lstat()
    except OSError:
        result = False
        return result
    result = not stat.S_ISLNK(dir_stat.st_mode) and stat.S_ISDIR(dir_stat.st_mode)
    return result


def is_regular_non_symlink_file(*, path: Path) -> bool:
    """Return whether ``path`` is a regular file and not a symbolic link.

    Args:
        path: Candidate filesystem path to inspect.
    Return:
        True when ``path`` exists as a regular non-symlink file, else False.
    """
    try:
        file_stat = path.lstat()
    except OSError:
        result = False
        return result
    result = not stat.S_ISLNK(file_stat.st_mode) and stat.S_ISREG(file_stat.st_mode)
    return result


def read_bounded_bytes(
    *,
    path: Path,
    max_bytes: int,
    allow_symlinks: bool = False,
) -> bytes | None:
    """Read a regular file completely only if its byte length does not exceed ``max_bytes``.

    Args:
        path: Candidate regular file path.
        max_bytes: Maximum permitted file size in bytes.
        allow_symlinks: Whether symbolic links may be followed on open.
    Return:
        File bytes when regular and within ``max_bytes``, or None if unsafe/too large.
    """
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    opened = _open_regular_fd(
        path=path,
        max_bytes=max_bytes,
        allow_symlinks=allow_symlinks,
    )
    if opened is None:
        result = None
        return result
    file_descriptor, _size_bytes = opened
    try:
        with os.fdopen(file_descriptor, "rb") as handle:
            raw_bytes = handle.read(max_bytes + 1)
    except OSError:
        result = None
        return result
    result = None if len(raw_bytes) > max_bytes else raw_bytes
    return result


def read_bounded_utf8_text(
    *,
    path: Path,
    max_bytes: int,
    allow_symlinks: bool = False,
    replace_errors: bool = False,
) -> str | None:
    """Read and decode a regular UTF-8 text file within ``max_bytes``.

    Args:
        path: Candidate regular file path.
        max_bytes: Maximum permitted file size in bytes.
        allow_symlinks: Whether symbolic links may be followed on open.
        replace_errors: Replace invalid UTF-8 sequences when true; reject when false.
    Return:
        Decoded UTF-8 text when valid and within ``max_bytes``, else None.
    """
    raw_bytes = read_bounded_bytes(
        path=path,
        max_bytes=max_bytes,
        allow_symlinks=allow_symlinks,
    )
    if raw_bytes is None:
        result = None
        return result
    errors_mode = "replace" if replace_errors else "strict"
    try:
        result = raw_bytes.decode("utf-8", errors=errors_mode)
    except UnicodeDecodeError:
        result = None
    return result


def read_bounded_utf8_prefix(
    *,
    path: Path,
    max_bytes: int,
    allow_symlinks: bool = False,
    replace_errors: bool = False,
) -> str | None:
    """Read and decode up to the first ``max_bytes`` of a regular UTF-8 file.

    Args:
        path: Candidate regular file path.
        max_bytes: Maximum leading bytes to read without rejecting larger files.
        allow_symlinks: Whether symbolic links may be followed on open.
        replace_errors: Replace invalid UTF-8 sequences when true; reject when false.
    Return:
        Decoded UTF-8 prefix text, or None when unsafe or invalid UTF-8.
    """
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    opened = _open_regular_fd(path=path, max_bytes=None, allow_symlinks=allow_symlinks)
    if opened is None:
        result = None
        return result
    file_descriptor, _size_bytes = opened
    try:
        with os.fdopen(file_descriptor, "rb") as handle:
            raw_bytes = handle.read(max_bytes)
    except OSError:
        result = None
        return result
    errors_mode = "replace" if replace_errors else "strict"
    try:
        result = raw_bytes.decode("utf-8", errors=errors_mode)
    except UnicodeDecodeError:
        result = None
    return result


_MAX_WILDCARD_SKILL_ROOTS = 64
_WILDCARD_SKIPPED_NAMES: tuple[str, ...] = (".git", "node_modules", "__pycache__", ".venv")


def resolve_safe_skill_root_dir(
    *,
    root_path: Path,
    parent_bound: Path | None,
) -> Path | None:
    """Verify a skill scan root directory exists, is not a symlink, and stays confined.

    Args:
        root_path: Candidate skill directory root.
        parent_bound: Optional parent root that must confine ``root_path``.
    Return:
        Canonical resolved scan root path, or None if missing or unsafe.
    """
    if root_path.is_symlink() or not root_path.is_dir():
        return None
    try:
        resolved = root_path.resolve(strict=True)
    except OSError:
        return None
    if parent_bound is not None and not resolved.is_relative_to(parent_bound):
        return None
    result = resolved
    return result


def skill_root_wildcard_base(*, raw_root: str) -> Path | None:
    """Return the non-symlink base directory before a single ``*`` wildcard segment, if any.

    Args:
        raw_root: Configured skill root string or wildcard pattern.
    Return:
        Expanded base directory Path before ``*``, or None when not a valid single-star pattern.
    """
    expanded = Path(raw_root).expanduser()
    parts = expanded.parts
    if ".." in parts or parts.count("*") != 1:
        return None
    if any(ch in raw_root for ch in ("?", "[", "]")):
        return None
    star_index = parts.index("*")
    if star_index == 0:
        return None
    base_dir = Path(*parts[:star_index])
    if any("*" in segment for segment in base_dir.parts):
        return None
    return base_dir


def expand_configured_skill_roots(*, raw_roots: tuple[str, ...]) -> tuple[Path, ...]:
    """Expand configured skill root paths and bounded single-``*`` patterns without symlinks.

    Args:
        raw_roots: Configured global or plugin skill root strings from GatewayRuntimeSettings.
    Return:
        Deduplicated tuple of canonical non-symlink skill scan root paths.
    """
    resolved_roots: list[Path] = []
    seen: set[Path] = set()
    for raw_root in raw_roots:
        expanded = Path(raw_root).expanduser()
        parts = expanded.parts
        if ".." in parts:
            continue
        if "*" in parts:
            base_dir = skill_root_wildcard_base(raw_root=raw_root)
            resolved_base = (
                resolve_safe_skill_root_dir(root_path=base_dir, parent_bound=None)
                if base_dir is not None
                else None
            )
            if resolved_base is None:
                continue
            star_index = parts.index("*")
            suffix_parts = parts[star_index + 1 :]
            if any("*" in segment for segment in suffix_parts):
                continue
            try:
                children = sorted(resolved_base.iterdir(), key=lambda entry: entry.name)
            except OSError:
                continue
            for child in children[:_MAX_WILDCARD_SKILL_ROOTS]:
                if (
                    child.name in _WILDCARD_SKIPPED_NAMES
                    or child.is_symlink()
                    or not child.is_dir()
                ):
                    continue
                candidate = child.joinpath(*suffix_parts) if suffix_parts else child
                resolved_child = resolve_safe_skill_root_dir(
                    root_path=candidate,
                    parent_bound=resolved_base,
                )
                if resolved_child is not None and resolved_child not in seen:
                    seen.add(resolved_child)
                    resolved_roots.append(resolved_child)
            continue
        if any(ch in raw_root for ch in ("*", "?", "[", "]")):
            continue
        resolved = resolve_safe_skill_root_dir(root_path=expanded, parent_bound=None)
        if resolved is not None and resolved not in seen:
            seen.add(resolved)
            resolved_roots.append(resolved)
    result = tuple(resolved_roots)
    return result


def read_bounded_tail_lines(
    *,
    path: Path,
    max_tail_bytes: int,
    tail_lines: int,
) -> tuple[bool, int, list[str]]:
    """Read trailing UTF-8 lines from the bounded end of a non-symlink regular file.

    Args:
        path: Candidate regular log file path.
        max_tail_bytes: Maximum trailing bytes to read from the end of the file.
        tail_lines: Maximum trailing lines to return.
    Return:
        Tuple of ``(available, total_size_bytes, bounded_tail_lines)``.
    """
    if max_tail_bytes < 0 or tail_lines < 0:
        raise ValueError("max_tail_bytes and tail_lines must be non-negative")
    opened = _open_regular_fd(path=path, max_bytes=None, allow_symlinks=False)
    if opened is None:
        unavailable: tuple[bool, int, list[str]] = (False, 0, [])
        return unavailable
    file_descriptor, size_bytes = opened
    try:
        with os.fdopen(file_descriptor, "rb") as handle:
            seek_offset = max(0, size_bytes - max_tail_bytes)
            handle.seek(seek_offset)
            raw_bytes = handle.read(max_tail_bytes)
    except OSError:
        unavailable = (False, 0, [])
        return unavailable
    decoded = raw_bytes.decode("utf-8", errors="replace")
    all_lines = decoded.splitlines()
    bounded_lines: list[str] = all_lines[-tail_lines:] if tail_lines > 0 else []
    result = (True, size_bytes, bounded_lines)
    return result
