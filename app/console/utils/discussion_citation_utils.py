"""Workspace-confined citation verification and bounded UTF-8 source snippet preview."""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import httpx

from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_not_found_error,
)
from app.console.schema.discussion.console_discussion_handoff_schema import (
    DiscussionCitationCheckItem,
    DiscussionSnippetLine,
    ReadDiscussionSourceSnippetResponse,
    VerifyDiscussionCitationsResponse,
)
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionCitationKindEnum,
)

_HASH_LINE_PATTERN = re.compile(r"^(?P<path>.+?)#L(?P<start>\d+)(?:-L?(?P<end>\d+))?$")
_COLON_LINE_PATTERN = re.compile(r"^(?P<path>.+?):(?P<start>\d+)(?:(?P<sep>[-:])(?P<end>\d+))?$")


@dataclass(frozen=True, slots=True, kw_only=True)
class _ParsedLineRange:
    clean_path: str
    start_line: int | None
    end_line: int | None
    error_reason: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _ResolvedWorkspaceFile:
    relative_path: str
    lines: tuple[str, ...]
    total_lines: int


def resolve_workspace_root(*, workspace_path: str) -> Path:
    """Validate and strictly resolve the workspace root directory.

    Args:
        workspace_path: Raw local workspace directory path supplied by caller.
    Return:
        Resolved canonical directory Path.
    """
    cleaned = workspace_path.strip()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise console_bad_request_error("Workspace path must be a clean absolute directory path")
    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute():
        raise console_bad_request_error("Workspace path must be an absolute directory path")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise console_bad_request_error(
            "Workspace path does not exist or cannot be resolved"
        ) from error
    if not resolved.is_dir():
        raise console_bad_request_error("Workspace path must point to an existing directory")
    if is_forbidden_workspace_directory(resolved_dir=resolved):
        raise console_bad_request_error(
            "Workspace path targets a forbidden system, credential, or excluded build directory"
        )
    return resolved


def _is_http_url_candidate(*, target: str) -> bool:
    lowered = target.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _strip_target_wrappers(*, raw_target: str) -> str:
    cleaned = raw_target.strip()
    if len(cleaned) >= 2 and cleaned.startswith("`") and cleaned.endswith("`"):
        cleaned = cleaned[1:-1].strip()
    if len(cleaned) >= 2 and cleaned.startswith("<") and cleaned.endswith(">"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _validate_line_bounds(
    *,
    clean_path: str,
    start: int,
    end: int | None,
    sep: str | None,
) -> _ParsedLineRange:
    if start < 1 or (end is not None and end < 1):
        return _ParsedLineRange(
            clean_path=clean_path,
            start_line=None,
            end_line=None,
            error_reason="Line numbers must be at least 1",
        )
    if end is None:
        return _ParsedLineRange(
            clean_path=clean_path, start_line=start, end_line=start, error_reason=None
        )
    if sep == ":" and end < start:
        # Handle line:column citations such as foo.py:42:5 cleanly as line 42.
        return _ParsedLineRange(
            clean_path=clean_path, start_line=start, end_line=start, error_reason=None
        )
    if end < start:
        return _ParsedLineRange(
            clean_path=clean_path,
            start_line=None,
            end_line=None,
            error_reason="End line must be greater than or equal to start line",
        )
    return _ParsedLineRange(
        clean_path=clean_path, start_line=start, end_line=end, error_reason=None
    )


def _parse_line_range(*, raw_path: str) -> _ParsedLineRange:
    hash_match = _HASH_LINE_PATTERN.fullmatch(raw_path)
    if hash_match is not None:
        end_raw = hash_match.group("end")
        return _validate_line_bounds(
            clean_path=hash_match.group("path"),
            start=int(hash_match.group("start")),
            end=int(end_raw) if end_raw is not None else None,
            sep="-",
        )
    colon_match = _COLON_LINE_PATTERN.fullmatch(raw_path)
    if colon_match is not None:
        end_raw = colon_match.group("end")
        return _validate_line_bounds(
            clean_path=colon_match.group("path"),
            start=int(colon_match.group("start")),
            end=int(end_raw) if end_raw is not None else None,
            sep=colon_match.group("sep"),
        )
    return _ParsedLineRange(clean_path=raw_path, start_line=None, end_line=None, error_reason=None)


def _decode_file_target(*, target: str) -> tuple[str, str | None]:
    decoded = unquote(target[len("file://") :]) if target.lower().startswith("file://") else target
    if not decoded:
        return "", "Citation target must not be empty"
    if any(ord(ch) < 32 for ch in decoded):
        return "", "Target contains invalid control characters"
    return decoded, None


def _has_windows_drive_prefix(*, path_text: str) -> bool:
    return len(path_text) >= 2 and path_text[0].isalpha() and path_text[1] == ":"


def _resolve_candidate_path(
    *,
    workspace_root: Path,
    file_path: str,
) -> tuple[Path | None, str | None]:
    if "\\" in file_path or _has_windows_drive_prefix(path_text=file_path):
        return None, "Invalid file path syntax"
    raw_candidate = Path(file_path)
    candidates: list[Path] = []
    if raw_candidate.is_absolute():
        if ".." in raw_candidate.parts:
            return None, "Path traversal segments are not permitted"
        candidates.append(raw_candidate)
    else:
        raw_parts = [part for part in file_path.split("/") if part not in {"", "."}]
        if not raw_parts or any(part == ".." for part in raw_parts):
            return None, "Path escapes workspace root"
        candidates.append(workspace_root.joinpath(*raw_parts))
        if len(raw_parts) >= 2 and raw_parts[0] == workspace_root.name:
            candidates.append(workspace_root.joinpath(*raw_parts[1:]))

    saw_escape = False
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(workspace_root):
            saw_escape = True
            continue
        return resolved, None
    if saw_escape:
        return None, "Path or symlink escapes workspace root"
    return None, "File does not exist inside workspace"


def _read_utf8_workspace_file(
    *,
    workspace_root: Path,
    resolved_file: Path,
) -> tuple[_ResolvedWorkspaceFile | None, str | None]:
    max_bytes = int(DiscussionBudgetEnum.MAX_SNIPPET_SOURCE_BYTES)
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        fd = os.open(resolved_file, flags)
    except OSError:
        return None, "File could not be opened safely"
    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            return None, "Target is not a regular file"
        if file_stat.st_size > max_bytes:
            return None, "File exceeds 2 MiB preview limit"
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            raw_bytes = handle.read(max_bytes + 1)
    except OSError:
        return None, "File read failed"
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw_bytes) > max_bytes:
        return None, "File exceeds 2 MiB preview limit"
    if b"\x00" in raw_bytes:
        return None, "Binary file cannot be verified as UTF-8 text"
    try:
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None, "File is not valid UTF-8 text"

    lines = tuple(decoded.splitlines())
    rel_path = resolved_file.relative_to(workspace_root).as_posix()
    return (
        _ResolvedWorkspaceFile(
            relative_path=rel_path,
            lines=lines,
            total_lines=len(lines),
        ),
        None,
    )


def _build_citation_item(
    *,
    raw_target: str,
    kind: DiscussionCitationKindEnum,
    verified: bool,
    reason: str | None,
    relative_path: str | None,
    start_line: int | None,
    end_line: int | None,
    total_lines: int | None,
) -> DiscussionCitationCheckItem:
    return DiscussionCitationCheckItem(
        rawTarget=raw_target,
        kind=kind,
        verified=verified,
        relativePath=relative_path,
        startLine=start_line,
        endLine=end_line,
        totalLines=total_lines,
        reason=reason,
    )


def _verify_url_target(*, raw_target: str, cleaned: str) -> DiscussionCitationCheckItem:
    if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.URL,
            verified=False,
            reason="URL contains invalid whitespace or control characters",
            relative_path=None,
            start_line=None,
            end_line=None,
            total_lines=None,
        )
    try:
        parsed = httpx.URL(cleaned)
    except httpx.InvalidURL:
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.URL,
            verified=False,
            reason="Malformed HTTP(S) URL",
            relative_path=None,
            start_line=None,
            end_line=None,
            total_lines=None,
        )
    valid = parsed.scheme in {"http", "https"} and bool(parsed.host)
    return _build_citation_item(
        raw_target=raw_target,
        kind=DiscussionCitationKindEnum.URL,
        verified=valid,
        reason=None if valid else "URL must specify http(s) scheme and host",
        relative_path=None,
        start_line=None,
        end_line=None,
        total_lines=None,
    )


def _verify_file_target(
    *,
    workspace_root: Path,
    raw_target: str,
    cleaned: str,
) -> DiscussionCitationCheckItem:
    decoded, decode_error = _decode_file_target(target=cleaned)
    if decode_error is not None:
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.FILE,
            verified=False,
            reason=decode_error,
            relative_path=None,
            start_line=None,
            end_line=None,
            total_lines=None,
        )
    parsed = _parse_line_range(raw_path=decoded)
    if parsed.error_reason is not None:
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.FILE,
            verified=False,
            reason=parsed.error_reason,
            relative_path=None,
            start_line=None,
            end_line=None,
            total_lines=None,
        )
    resolved_file, resolve_error = _resolve_candidate_path(
        workspace_root=workspace_root,
        file_path=parsed.clean_path,
    )
    if resolved_file is None:
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.FILE,
            verified=False,
            start_line=parsed.start_line,
            end_line=parsed.end_line,
            reason=resolve_error,
            relative_path=None,
            total_lines=None,
        )
    loaded, read_error = _read_utf8_workspace_file(
        workspace_root=workspace_root,
        resolved_file=resolved_file,
    )
    if loaded is None:
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.FILE,
            verified=False,
            start_line=parsed.start_line,
            end_line=parsed.end_line,
            reason=read_error,
            relative_path=None,
            total_lines=None,
        )
    if parsed.start_line is not None and (
        parsed.start_line > loaded.total_lines
        or (parsed.end_line is not None and parsed.end_line > loaded.total_lines)
    ):
        return _build_citation_item(
            raw_target=raw_target,
            kind=DiscussionCitationKindEnum.FILE,
            verified=False,
            relative_path=loaded.relative_path,
            start_line=parsed.start_line,
            end_line=parsed.end_line,
            total_lines=loaded.total_lines,
            reason=f"Requested line range exceeds file length ({loaded.total_lines} lines)",
        )
    return _build_citation_item(
        raw_target=raw_target,
        kind=DiscussionCitationKindEnum.FILE,
        verified=True,
        relative_path=loaded.relative_path,
        start_line=parsed.start_line,
        end_line=parsed.end_line,
        total_lines=loaded.total_lines,
        reason=None,
    )


def verify_workspace_citations(
    *,
    workspace_path: str,
    targets: list[str],
) -> VerifyDiscussionCitationsResponse:
    """Verify cited workspace files and URLs inside an existing workspace root.

    Args:
        workspace_path: Absolute local workspace directory path.
        targets: Ordered list of raw citation target strings.
    Return:
        VerifyDiscussionCitationsResponse preserving request target order.
    """
    workspace_root = resolve_workspace_root(workspace_path=workspace_path)
    items: list[DiscussionCitationCheckItem] = []
    for raw_target in targets:
        cleaned = _strip_target_wrappers(raw_target=raw_target)
        if _is_http_url_candidate(target=cleaned):
            items.append(_verify_url_target(raw_target=raw_target, cleaned=cleaned))
        else:
            items.append(
                _verify_file_target(
                    workspace_root=workspace_root,
                    raw_target=raw_target,
                    cleaned=cleaned,
                )
            )
    result = VerifyDiscussionCitationsResponse(items=items)
    return result


def read_workspace_source_snippet(
    *,
    workspace_path: str,
    relative_path: str,
    start_line: int | None,
    end_line: int | None,
) -> ReadDiscussionSourceSnippetResponse:
    """Read a bounded line-numbered UTF-8 preview window from a workspace file.

    Args:
        workspace_path: Absolute local workspace directory path.
        relative_path: Workspace-relative file path (or leading workspace folder prefix).
        start_line: Optional 1-based focus start line.
        end_line: Optional 1-based focus end line.
    Return:
        ReadDiscussionSourceSnippetResponse clamped to at most 120 lines.
    """
    workspace_root = resolve_workspace_root(workspace_path=workspace_path)
    decoded, decode_error = _decode_file_target(target=relative_path.strip())
    if decode_error is not None:
        raise console_bad_request_error(decode_error)
    parsed = _parse_line_range(raw_path=decoded)
    if parsed.error_reason is not None:
        raise console_bad_request_error(parsed.error_reason)
    if Path(parsed.clean_path).is_absolute():
        raise console_bad_request_error("Source snippet path must be relative to workspace root")

    resolved_file, resolve_error = _resolve_candidate_path(
        workspace_root=workspace_root,
        file_path=parsed.clean_path,
    )
    if resolved_file is None:
        if resolve_error == "File does not exist inside workspace":
            raise console_not_found_error(resolve_error)
        raise console_bad_request_error(resolve_error or "Invalid source snippet path")

    loaded, read_error = _read_utf8_workspace_file(
        workspace_root=workspace_root,
        resolved_file=resolved_file,
    )
    if loaded is None:
        raise console_bad_request_error(read_error or "Source snippet could not be read")

    if loaded.total_lines == 0:
        return ReadDiscussionSourceSnippetResponse(
            relativePath=loaded.relative_path,
            startLine=0,
            endLine=0,
            totalLines=0,
            lines=[],
        )

    effective_start = start_line if start_line is not None else parsed.start_line
    effective_end = end_line if end_line is not None else parsed.end_line
    if (
        effective_start is not None
        and effective_end is not None
        and effective_end < effective_start
    ):
        raise console_bad_request_error("endLine must be greater than or equal to startLine")

    context = int(DiscussionBudgetEnum.SNIPPET_CONTEXT_LINES)
    max_window = int(DiscussionBudgetEnum.MAX_SNIPPET_WINDOW_LINES)
    if effective_start is None and effective_end is None:
        window_start = 1
        window_end = min(loaded.total_lines, max_window)
    else:
        anchor_start = effective_start if effective_start is not None else effective_end
        if anchor_start is None:
            raise console_bad_request_error("Start or end line must be provided")
        clamped_start = max(1, min(anchor_start, loaded.total_lines))
        anchor_end = effective_end if effective_end is not None else clamped_start
        clamped_end = max(clamped_start, min(anchor_end, loaded.total_lines))
        window_start = max(1, clamped_start - context)
        window_end = min(loaded.total_lines, clamped_end + context)
        if window_end - window_start + 1 > max_window:
            window_end = window_start + max_window - 1

    snippet_lines = [
        DiscussionSnippetLine(lineNumber=line_no, content=loaded.lines[line_no - 1])
        for line_no in range(window_start, window_end + 1)
    ]
    result = ReadDiscussionSourceSnippetResponse(
        relativePath=loaded.relative_path,
        startLine=window_start,
        endLine=window_end,
        totalLines=loaded.total_lines,
        lines=snippet_lines,
    )
    return result
