"""Symlink-aware, byte-bounded filesystem reading helpers."""

import base64
import binascii
import os
import stat
from pathlib import Path

_BLOCK_SCALAR_MARKERS: tuple[str, ...] = (">", ">-", "|", "|-")
SKIPPED_SKILL_DIRECTORY_NAMES: tuple[str, ...] = (
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
)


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


def lstat_token(*, path: Path) -> str:
    """Read a non-following stat fingerprint token for one filesystem entry.

    Args:
        path: Candidate filesystem path.
    Return:
        Deterministic stat token, or ``"0:0"`` when absent or inaccessible.
    """
    try:
        entry_stat = path.lstat()
    except OSError:
        return "0:0"
    return (
        f"{entry_stat.st_mtime_ns}:{entry_stat.st_ctime_ns}:"
        f"{entry_stat.st_size}:{entry_stat.st_ino}:{entry_stat.st_mode}"
    )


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
    return Path(decoded)


def is_confined_regular_path(*, candidate: Path, resolved_root: Path) -> bool:
    """Verify a candidate exists without symlinks and resolves inside ``resolved_root``.

    Args:
        candidate: Directory or file path being inspected.
        resolved_root: Canonical scan root boundary.
    Return:
        True only when non-symlink and confined within ``resolved_root``.
    """
    if candidate.is_symlink():
        return False
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_relative_to(resolved_root)


def sorted_confined_subdirs(*, directory: Path, resolved_root: Path) -> tuple[Path, ...]:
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
        return ()
    return tuple(
        child
        for child in children
        if child.name not in SKIPPED_SKILL_DIRECTORY_NAMES
        and is_confined_regular_path(candidate=child, resolved_root=resolved_root)
        and child.is_dir()
    )


def strip_control_chars(*, value: str) -> str:
    """Normalize whitespace and drop ASCII control characters from parsed metadata.

    Args:
        value: Raw metadata scalar extracted from frontmatter.
    Return:
        Single-line cleaned text free of control bytes.
    """
    cleaned = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in value)
    return " ".join(cleaned.split())


def unquote_frontmatter_scalar(*, raw_value: str) -> str:
    """Remove matching outer single or double YAML quotes if present.

    Args:
        raw_value: Trimmed scalar value text.
    Return:
        Unquoted string value.
    """
    if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
        return raw_value[1:-1]
    return raw_value


def extract_frontmatter_lines(*, text: str) -> tuple[list[str], list[str]] | None:
    """Split text into lines inside leading ``---`` YAML frontmatter fences and body lines.

    Args:
        text: UTF-8 text read from SKILL.md.
    Return:
        ``(frontmatter_lines, body_lines)`` excluding delimiters, or None when unclosed/absent.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() in {"---", "..."}:
            return (lines[1:index], lines[index + 1 :])
    return None


def consume_frontmatter_block_scalar(*, lines: list[str], start_index: int) -> tuple[str, int]:
    """Consume indented multi-line YAML block scalar continuation lines.

    Args:
        lines: Frontmatter lines inside delimiters.
        start_index: Line index immediately after the block scalar indicator.
    Return:
        ``(joined_text, next_line_index)``.
    """
    parts: list[str] = []
    index = start_index
    while index < len(lines):
        raw_line = lines[index]
        if not raw_line.strip():
            index += 1
            continue
        if raw_line[0] not in {" ", "\t"}:
            break
        parts.append(raw_line.strip())
        index += 1
    return (" ".join(parts), index)


def parse_frontmatter_fields(*, lines: list[str]) -> dict[str, str]:
    """Parse flat top-level scalar fields from YAML frontmatter lines into cleaned strings.

    Args:
        lines: Frontmatter lines inside delimiters.
    Return:
        Mapping of lower-cased top-level keys to cleaned scalar string values.
    """
    parsed: dict[str, str] = {}
    index = 0
    while index < len(lines):
        raw_line = lines[index]
        index += 1
        if not raw_line.strip() or raw_line[0] in {" ", "\t"} or raw_line.lstrip().startswith("#"):
            continue
        if ":" not in raw_line:
            continue
        key, raw_value = raw_line.split(":", 1)
        key_clean = key.strip().lower()
        value_clean = raw_value.strip()
        if value_clean in _BLOCK_SCALAR_MARKERS:
            value_clean, index = consume_frontmatter_block_scalar(lines=lines, start_index=index)
        parsed[key_clean] = strip_control_chars(
            value=unquote_frontmatter_scalar(raw_value=value_clean)
        )
    return parsed
