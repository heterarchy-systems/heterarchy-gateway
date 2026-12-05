"""Token estimation and preset-aware skill budget validation for Console Discussion BFF."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from app.console.exceptions.console_exceptions import console_invalid_error
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionContextPresetEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedSkillBudgetEntryDto:
    """One resolved Discussion skill entry tracked for deduplicated token budget enforcement."""

    participant_id: str | None
    skill_id: str
    content_sha256: str
    tokens: int


def estimate_tokens_utf8(*, text: str) -> int:
    """Estimate token count from UTF-8 byte length using canonical ceil(bytes / 3).

    Args:
        text: Arbitrary UTF-8 string whose token footprint should be estimated.
    Return:
        Estimated token count matching Rust ``text.len().div_ceil(3)`` and TypeScript.
    """
    token_count = (len(text.encode("utf-8")) + 2) // 3
    return token_count


def resolve_context_preset(
    *,
    context_preset: DiscussionContextPresetEnum | None,
) -> DiscussionContextPresetEnum:
    """Normalize an optional Discussion context preset to its canonical enum member.

    Args:
        context_preset: Optional caller-supplied context preset enum member.
    Return:
        Canonical ``DiscussionContextPresetEnum`` member, defaulting to ``STANDARD``.
    """
    resolved = (
        DiscussionContextPresetEnum(context_preset)
        if context_preset is not None
        else DiscussionContextPresetEnum.STANDARD
    )
    return resolved


def seat_skill_token_limit(*, context_preset: DiscussionContextPresetEnum) -> int:
    """Return the per-seat injected skill token budget for a Discussion context preset.

    Args:
        context_preset: Resolved Discussion context preset.
    Return:
        Maximum deduplicated token count allowed for room plus one seat or assistant scope.
    """
    limit = (
        int(DiscussionBudgetEnum.DEEP_SEAT_SKILL_TOKENS)
        if context_preset == DiscussionContextPresetEnum.DEEP
        else int(DiscussionBudgetEnum.STANDARD_SEAT_SKILL_TOKENS)
    )
    return limit


def session_unique_skill_token_limit(*, context_preset: DiscussionContextPresetEnum) -> int:
    """Return the session-wide unique skill token budget for a Discussion context preset.

    Args:
        context_preset: Resolved Discussion context preset.
    Return:
        Maximum deduplicated unique skill token count across the entire session.
    """
    limit = (
        int(DiscussionBudgetEnum.DEEP_TOTAL_UNIQUE_SKILL_TOKENS)
        if context_preset == DiscussionContextPresetEnum.DEEP
        else int(DiscussionBudgetEnum.STANDARD_TOTAL_UNIQUE_SKILL_TOKENS)
    )
    return limit


def build_resolved_skill_budget_entry(
    *,
    participant_id: str | None,
    skill_id: str,
    content: str,
) -> ResolvedSkillBudgetEntryDto:
    """Validate per-skill token ceiling and construct a hashed budget tracking entry.

    Args:
        participant_id: Target scope identifier (``None`` for room, seat id, or ``{pid}:assistant``).
        skill_id: Preserved skill identifier forwarded to Orchestration.
        content: Trimmed full ``SKILL.md`` UTF-8 text.
    Return:
        Immutable ``ResolvedSkillBudgetEntryDto`` containing SHA-256 digest and token estimate.
    """
    max_tokens = int(DiscussionBudgetEnum.MAX_SKILL_INSTRUCTION_TOKENS)
    skill_tokens = estimate_tokens_utf8(text=content)
    if skill_tokens > max_tokens:
        raise console_invalid_error(
            message=(
                f"SkillLimitExceeded: SKILL.md for '{skill_id}' (~{skill_tokens} tokens) "
                f"exceeds the {max_tokens}-token per-skill limit"
            )
        )
    content_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
    entry = ResolvedSkillBudgetEntryDto(
        participant_id=participant_id,
        skill_id=skill_id,
        content_sha256=content_sha256,
        tokens=skill_tokens,
    )
    return entry


def enforce_discussion_skill_token_budgets(
    *,
    entries: Sequence[ResolvedSkillBudgetEntryDto],
    context_preset: DiscussionContextPresetEnum,
) -> None:
    """Enforce per-seat union and session-wide unique deduplicated skill token budgets.

    Room skills (``participant_id is None``) are injected into every speaking seat and every
    assistant scope; each scope's injected total deduplicates by ``(skill_id, content_sha256)``.
    Session-wide storage deduplicates across all scopes by ``(skill_id, content_sha256)``.

    Args:
        entries: Resolved skill budget entries across room, speaking seats, and assistants.
        context_preset: Effective Discussion context preset controlling both ceilings.
    Return:
        None. Raises HTTP 422 ``SkillLimitExceeded`` when any cap is exceeded.
    """
    resolved_preset = resolve_context_preset(context_preset=context_preset)
    seat_cap = seat_skill_token_limit(context_preset=resolved_preset)
    session_cap = session_unique_skill_token_limit(context_preset=resolved_preset)

    room_unique: dict[tuple[str, str], int] = {}
    by_scope: dict[str, dict[tuple[str, str], int]] = {}
    session_unique: dict[tuple[str, str], int] = {}

    for entry in entries:
        dedup_key = (entry.skill_id, entry.content_sha256)
        session_unique[dedup_key] = entry.tokens
        if entry.participant_id is None:
            room_unique[dedup_key] = entry.tokens
        else:
            scope_map = by_scope.setdefault(entry.participant_id, {})
            scope_map[dedup_key] = entry.tokens

    room_tokens = sum(room_unique.values())
    if room_tokens > seat_cap:
        raise console_invalid_error(
            message=(
                f"SkillLimitExceeded: room skills (~{room_tokens} tokens) exceed the "
                f"{seat_cap}-token per-seat limit (preset '{resolved_preset.value}')"
            )
        )

    for scope_pid, scope_unique in by_scope.items():
        combined: dict[tuple[str, str], int] = dict(room_unique)
        combined.update(scope_unique)
        combined_tokens = sum(combined.values())
        if combined_tokens > seat_cap:
            scope_label = (
                f"assistant '{scope_pid}'"
                if scope_pid.endswith(":assistant")
                else f"seat '{scope_pid}'"
            )
            raise console_invalid_error(
                message=(
                    f"SkillLimitExceeded: {scope_label} skills (~{combined_tokens} tokens) "
                    f"exceed the {seat_cap}-token per-seat limit (preset '{resolved_preset.value}')"
                )
            )

    session_tokens = sum(session_unique.values())
    if session_tokens > session_cap:
        raise console_invalid_error(
            message=(
                f"SkillLimitExceeded: unique Discussion skill instructions "
                f"(~{session_tokens} tokens) exceed the {session_cap}-token session limit "
                f"(preset '{resolved_preset.value}')"
            )
        )
