"""Workspace working-directory resolution and attached SKILL.md context budgeting."""

import json
from pathlib import Path

from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.hub.console_hub_schema import ClientSkillItem
from app.console.utils.json_field_utils import as_json_array, as_json_object
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.console.utils.skill_scan_utils import (
    read_antigravity_skills,
    read_codex_skills,
    scan_skills_in_dir,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatBudgetEnum
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import read_bounded_utf8_text

_SKILL_MD_MAX_BYTES = 1_048_576


def resolve_chat_working_directory(*, workspace_path: str | None) -> Path | None:
    """Resolve a requested local directory without silently changing its scope.

    Args:
        workspace_path: Optional absolute local directory path supplied by the request.
    Return:
        Resolved directory, or None when no workspace path was supplied.
    Raises:
        HTTPException: An explicit path is missing, unreadable, or not a directory.
    """
    if workspace_path is None:
        return None
    cleaned = workspace_path.strip()
    if not cleaned:
        return None
    try:
        candidate = Path(cleaned).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise console_invalid_error(
            message="The requested workspace directory is no longer available."
        ) from error
    if not candidate.is_dir():
        raise console_invalid_error(
            message="The requested workspace path must refer to an existing directory."
        )
    if is_forbidden_workspace_directory(resolved_dir=candidate):
        raise console_invalid_error(
            message="The requested workspace path targets a forbidden directory."
        )
    return candidate


def _read_workspace_skills(*, workspace_root: Path) -> list[ClientSkillItem]:
    """Scan non-symlink ``.agents/skills`` and ``.codex/skills`` inside a workspace root.

    Matches the workspace skill root confinement rules of ``skill_catalog_scanner``.

    Args:
        workspace_root: Existing resolved workspace root directory.
    Return:
        Ordered list of workspace-scoped ClientSkillItem entries.
    """
    if workspace_root.is_symlink() or not workspace_root.is_dir():
        return []
    try:
        resolved_ws = workspace_root.resolve(strict=True)
    except OSError:
        return []
    discovered: list[ClientSkillItem] = []
    for folder_name, client_name in ((".agents", "workspace"), (".codex", "codex")):
        parent_dir = resolved_ws / folder_name
        if parent_dir.is_symlink() or not parent_dir.is_dir():
            continue
        skills_dir = parent_dir / "skills"
        if skills_dir.is_symlink() or not skills_dir.is_dir():
            continue
        try:
            resolved_skills = skills_dir.resolve(strict=True)
        except OSError:
            continue
        if not resolved_skills.is_relative_to(resolved_ws):
            continue
        discovered.extend(
            scan_skills_in_dir(
                root=resolved_skills,
                client_name=client_name,
                allow_symlinks=False,
            )
        )
    return discovered


def _discover_installed_skill_map(
    *, workspace_root: Path | None = None
) -> dict[str, ClientSkillItem]:
    """Index workspace, Antigravity, and Codex skills by lowercase skill identifier.

    Workspace skills take precedence when ``workspace_root`` is supplied.

    Args:
        workspace_root: Optional resolved local workspace directory.
    Return:
        Case-folded mapping from skill id (and name when distinct) to its ClientSkillItem.
    """
    indexed: dict[str, ClientSkillItem] = {}
    workspace_items: list[ClientSkillItem] = (
        _read_workspace_skills(workspace_root=workspace_root) if workspace_root is not None else []
    )
    for item in (*workspace_items, *read_antigravity_skills(), *read_codex_skills()):
        key = item.id.strip().casefold()
        if key and key not in indexed:
            indexed[key] = item
    return indexed


def resolve_attached_skill_instructions(
    *,
    raw_skills: tuple[str, ...],
    workspace_root: Path | None = None,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Read bounded SKILL.md contents and report any requested skill that could not be resolved.

    Args:
        raw_skills: Raw skill identifiers requested by the client.
        workspace_root: Optional workspace root scanned for ``.agents/skills`` and ``.codex/skills``.
    Return:
        Tuple ``(loaded_skills, unresolved_skill_ids)`` where ``loaded_skills`` is an ordered list
        of ``(skill_id, bounded_markdown_body)`` pairs and ``unresolved_skill_ids`` lists any
        requested skill whose SKILL.md could not be located or read as non-empty text.
    """
    if not raw_skills:
        return ([], [])
    installed = _discover_installed_skill_map(workspace_root=workspace_root)

    per_skill_limit = int(ConsoleChatBudgetEnum.SKILL_CONTENT_MAX_CHARS)
    total_remaining = int(ConsoleChatBudgetEnum.SKILL_CONTEXT_TOTAL_MAX_CHARS)
    seen: set[str] = set()
    loaded: list[tuple[str, str]] = []
    unresolved: list[str] = []

    for raw_item in raw_skills:
        cleaned = raw_item.strip().lstrip("$")
        lookup_key = cleaned.casefold()
        if not lookup_key:
            unresolved.append(raw_item)
            continue
        if lookup_key in seen:
            continue
        seen.add(lookup_key)
        matched = installed.get(lookup_key)
        if matched is None:
            unresolved.append(cleaned)
            continue
        skill_path = Path(matched.source_path)
        raw_body = read_bounded_utf8_text(
            path=skill_path,
            max_bytes=_SKILL_MD_MAX_BYTES,
            allow_symlinks=False,
            replace_errors=True,
        )
        if raw_body is None:
            unresolved.append(cleaned)
            continue
        body = raw_body.strip()
        if not body:
            unresolved.append(cleaned)
            continue
        if total_remaining <= 0:
            unresolved.append(cleaned)
            continue
        budget = min(per_skill_limit, total_remaining)
        excerpt = body[:budget]
        loaded.append((matched.id, excerpt))
        total_remaining -= len(excerpt)
    return (loaded, unresolved)


def load_attached_skill_instructions(
    *,
    raw_skills: tuple[str, ...],
    workspace_root: Path | None = None,
) -> list[tuple[str, str]]:
    """Read bounded SKILL.md contents for each requested skill that exists locally.

    Args:
        raw_skills: Raw skill identifiers from the console chat request.
        workspace_root: Optional workspace root scanned alongside global skill directories.
    Return:
        Ordered list of (skill_id, bounded_markdown_body) tuples.
    """
    loaded, _unresolved = resolve_attached_skill_instructions(
        raw_skills=raw_skills,
        workspace_root=workspace_root,
    )
    return loaded


def prepend_skill_context(
    *, prompt: str, attached_skills: tuple[str, ...], workspace_root: Path | None = None
) -> str:
    """Prepend resolved local SKILL.md instructions to a CLI prompt when matched.

    Args:
        prompt: Base CLI prompt built from prior thread context and current message.
        attached_skills: Requested skill identifiers for this turn.
        workspace_root: Verified local workspace root for project-scoped skills.
    Return:
        Prompt enriched with attached skill instructions, or unchanged prompt if none matched.
    """
    loaded = load_attached_skill_instructions(
        raw_skills=attached_skills, workspace_root=workspace_root
    )
    if not loaded:
        return prompt
    sections = [
        "Apply the following attached skill instructions for this turn while obeying all sandbox boundaries.",
        *(
            f'<attached_skill id="{skill_id}">\n{content}\n</attached_skill>'
            for skill_id, content in loaded
        ),
        f"User prompt:\n{prompt}",
    ]
    result = "\n\n".join(sections)
    return result


def _select_budgeted_turns(*, turns: list[JsonValue], char_budget: int) -> list[JsonValue]:
    """Keep the opening turn plus the most recent turns within char_budget.

    Args:
        turns: Full chronological `previousTurns` array from the discussion request.
        char_budget: Maximum serialized character budget allocated to `previousTurns`.
    Return:
        Compacted `previousTurns` list preserving opening and newest context.
    """
    if len(turns) <= 1:
        result = list(turns)
        return result
    opening_serialized = json.dumps(turns[0], ensure_ascii=False, separators=(",", ":"))
    used = len(opening_serialized) + 64
    kept_tail: list[JsonValue] = []
    for item in reversed(turns[1:]):
        item_len = len(json.dumps(item, ensure_ascii=False, separators=(",", ":"))) + 1
        if used + item_len > char_budget and kept_tail:
            break
        kept_tail.append(item)
        used += item_len
    omitted_count = (len(turns) - 1) - len(kept_tail)
    notice: list[JsonValue] = (
        [
            {
                "role": "context_budget_notice",
                "text": f"[백엔드 문맥 예산으로 이전 중간 발언 {omitted_count}건 생략]",
            }
        ]
        if omitted_count > 0
        else []
    )
    result = [turns[0], *notice, *reversed(kept_tail)]
    return result


def _compact_discussion_payload(*, prompt: str, max_chars: int) -> str:
    """Compact embedded discussion `previousTurns` JSON when a prompt exceeds max_chars.

    Args:
        prompt: Candidate CLI prompt string.
        max_chars: Backend character budget.
    Return:
        Compacted prompt preserving instructions, goal, opening turn, and latest turns.
    """
    marker_idx = prompt.rfind('\n\n{"goal":')
    if marker_idx == -1:
        return prompt
    prefix = prompt[:marker_idx]
    try:
        decoded = decode_json(payload=prompt[marker_idx + 2 :].encode("utf-8"))
    except ValueError:
        return prompt
    obj = as_json_object(value=decoded)
    turns_raw = as_json_array(value=obj.get("previousTurns")) if obj is not None else None
    if obj is None or turns_raw is None:
        return prompt
    goal_len = len(str(obj.get("goal", "")))
    turn_budget = max(4_000, max_chars - len(prefix) - goal_len - 256)
    compacted_payload: JsonObject = {
        **obj,
        "previousTurns": _select_budgeted_turns(turns=turns_raw, char_budget=turn_budget),
    }
    serialized = json.dumps(compacted_payload, ensure_ascii=False, separators=(",", ":"))
    result = f"{prefix}\n\n{serialized}"
    return result


def _cap_utf8_prompt(*, prompt: str, max_chars: int, max_bytes: int) -> str:
    """Enforce final character and UTF-8 byte bounds so CLI argv never exceeds OS ARG_MAX.

    Args:
        prompt: Prompt string after optional structured compaction.
        max_chars: Maximum character count.
        max_bytes: Maximum UTF-8 byte count.
    Return:
        Bounded UTF-8 safe prompt string.
    """
    char_bounded = (
        prompt
        if len(prompt) <= max_chars
        else (
            f"{prompt[: max_chars // 3]}\n\n...[백엔드 문맥 예산 조정]...\n\n"
            f"{prompt[-(max_chars - max_chars // 3 - 40) :]}"
        )
    )
    encoded = char_bounded.encode("utf-8")
    if len(encoded) <= max_bytes:
        return char_bounded
    head_bytes = max_bytes // 3
    tail_bytes = max(1_024, max_bytes - head_bytes - 96)
    head_text = encoded[:head_bytes].decode("utf-8", errors="ignore")
    tail_text = encoded[-tail_bytes:].decode("utf-8", errors="ignore")
    result = f"{head_text}\n\n...[백엔드 UTF-8 문맥 예산 조정]...\n\n{tail_text}"
    return result


def bound_cli_prompt_budget(
    *,
    prompt: str,
    max_chars: int = int(ConsoleChatBudgetEnum.CONTEXT_CHARACTER_LIMIT),
    max_bytes: int = int(ConsoleChatBudgetEnum.CLI_PROMPT_MAX_UTF8_BYTES),
) -> str:
    """Apply backend-owned prompt context budgeting for local CLI execution.

    Args:
        prompt: Assembled CLI prompt including prior messages and attached skills.
        max_chars: Maximum character budget before backend compaction.
        max_bytes: Maximum UTF-8 byte budget before argv safe bounding.
    Return:
        Verbatim prompt when within budget, or backend-compacted prompt otherwise.
    """
    if len(prompt) <= max_chars and len(prompt.encode("utf-8")) <= max_bytes:
        return prompt
    compacted = _compact_discussion_payload(prompt=prompt, max_chars=max_chars)
    result = _cap_utf8_prompt(prompt=compacted, max_chars=max_chars, max_bytes=max_bytes)
    return result
