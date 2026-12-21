"""Tier-0 multi-window (1h/24h/7d) triage, forced full audits, and scout-miss tracking."""

from __future__ import annotations

from dataclasses import dataclass

from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleTier0CompletionTokenEnum,
    ScheduleTier0PromptTagEnum,
    ScheduleTier0StateMapEnum,
    ScheduleTier0TriageReasonEnum,
    ScheduleTier0WindowEnum,
)
from app.shared.types.base_types import JsonObject


@dataclass(frozen=True, slots=True, kw_only=True)
class Tier0TriageDecision:
    """Deterministic Tier-0 gate decision for one admitted schedule tick."""

    skip_zero_cost: bool
    forced_full_audit: bool
    reason: ScheduleTier0TriageReasonEnum


def _extract_window_bps_map(
    *, state_json: JsonObject, key: ScheduleTier0StateMapEnum
) -> dict[str, int] | None:
    """Extract a complete non-negative integer 1h/24h/7d bps mapping if present and valid.

    Args:
        state_json: Persisted ScheduleORM.tier0_state_json mapping.
        key: Tier-0 state map to read.
    Return:
        Dictionary keyed by ``1h``, ``24h``, ``7d`` with integer values, or None.
    """
    raw_map = state_json.get(key.value)
    if not isinstance(raw_map, dict):
        return None
    parsed: dict[str, int] = {}
    for window_key in ScheduleTier0WindowEnum:
        key_name = window_key.value
        raw_val = raw_map.get(key_name)
        if isinstance(raw_val, bool) or not isinstance(raw_val, int):
            return None
        parsed[key_name] = raw_val
    return parsed


def merge_tier0_state_json(
    *,
    existing: JsonObject | None,
    thresholds_bps: dict[str, int] | None,
    incoming_state: JsonObject | None,
) -> JsonObject | None:
    """Merge optional Tier-0 state updates and validated 1h/24h/7d thresholds cleanly.

    Args:
        existing: Previously persisted ScheduleORM.tier0_state_json, or None.
        thresholds_bps: Optional validated ``{"1h": int, "24h": int, "7d": int}`` thresholds.
        incoming_state: Optional caller-supplied Tier-0 state payload.
    Return:
        Merged JSON object to store in ScheduleORM.tier0_state_json, or None.
    """
    if thresholds_bps is None and incoming_state is None:
        return existing
    merged: JsonObject = dict(existing) if existing is not None else {}
    if incoming_state is not None:
        for key, value in incoming_state.items():
            merged[key] = value
    if thresholds_bps is not None:
        merged["thresholds_bps"] = {
            window_key.value: thresholds_bps[window_key.value]
            for window_key in ScheduleTier0WindowEnum
        }
    return merged


def evaluate_tier0_tick(
    *,
    schedule: ScheduleORM,
    next_tick_count: int,
    has_active_escalation: bool,
) -> Tier0TriageDecision:
    """Decide whether a scheduled tick skips at 0 LLM cost, runs normally, or forces full audit.

    Args:
        schedule: Loaded ScheduleORM row for the due schedule.
        next_tick_count: Incremented tier0_tick_count assigned to this admitted tick.
        has_active_escalation: True when a parked occurrence or active review escalation exists.
    Return:
        Immutable Tier0TriageDecision describing execution disposition.
    """
    every_k = schedule.forced_full_audit_every_k
    if every_k is not None and every_k > 0 and next_tick_count % every_k == 0:
        return Tier0TriageDecision(
            skip_zero_cost=False,
            forced_full_audit=True,
            reason=ScheduleTier0TriageReasonEnum.FORCED_FULL_AUDIT_CADENCE,
        )
    if has_active_escalation or schedule.deadman_alerted_at_ms is not None:
        return Tier0TriageDecision(
            skip_zero_cost=False,
            forced_full_audit=False,
            reason=ScheduleTier0TriageReasonEnum.ACTIVE_ESCALATION_OR_DEADMAN,
        )
    state_json = schedule.tier0_state_json
    if state_json is None:
        return Tier0TriageDecision(
            skip_zero_cost=False,
            forced_full_audit=False,
            reason=ScheduleTier0TriageReasonEnum.NO_TIER0_OBSERVATIONS,
        )
    thresholds = _extract_window_bps_map(
        state_json=state_json,
        key=ScheduleTier0StateMapEnum.THRESHOLDS_BPS,
    )
    windows = _extract_window_bps_map(
        state_json=state_json,
        key=ScheduleTier0StateMapEnum.WINDOWS_BPS,
    )
    if thresholds is None or windows is None:
        return Tier0TriageDecision(
            skip_zero_cost=False,
            forced_full_audit=False,
            reason=ScheduleTier0TriageReasonEnum.INCOMPLETE_TIER0_WINDOWS,
        )
    if all(
        thresholds[window_key.value] >= 0
        and abs(windows[window_key.value]) < thresholds[window_key.value]
        for window_key in ScheduleTier0WindowEnum
    ):
        return Tier0TriageDecision(
            skip_zero_cost=True,
            forced_full_audit=False,
            reason=ScheduleTier0TriageReasonEnum.ALL_WINDOWS_BELOW_THRESHOLD,
        )
    return Tier0TriageDecision(
        skip_zero_cost=False,
        forced_full_audit=False,
        reason=ScheduleTier0TriageReasonEnum.WINDOW_THRESHOLD_BREACHED,
    )


def build_forced_full_audit_prompt(*, base_text: str) -> str:
    """Idempotently prefix a prompt with the forced full-audit marker.

    Args:
        base_text: Original or continuity-prefixed execution prompt text.
    Return:
        Prompt text tagged with TIER0_FORCED_FULL_AUDIT_TAG.
    """
    stripped = base_text.strip()
    tag = ScheduleTier0PromptTagEnum.FORCED_FULL_AUDIT.value
    if stripped.startswith(tag):
        return base_text
    header = (
        f"{tag} Periodic Tier-0 scout audit tick. "
        "Execute full independent verification regardless of low delta readings and emit "
        "NO_TRADE or SAFE_NO_OP when no action is justified.\n\n"
    )
    return f"{header}{base_text}"


def is_forced_full_audit_prompt(*, prompt_text: str) -> bool:
    """Report whether an occurrence prompt carries the forced full-audit tag.

    Args:
        prompt_text: Persisted occurrence prompt text.
    Return:
        True when TIER0_FORCED_FULL_AUDIT_TAG is present.
    """
    return ScheduleTier0PromptTagEnum.FORCED_FULL_AUDIT.value in prompt_text


def record_forced_audit_completion(
    *,
    schedule: ScheduleORM,
    occurrence: ScheduledOccurrenceORM,
    result_summary: str | None,
) -> bool:
    """Increment tier0_scout_miss_count if a forced full audit did not conclude NO_TRADE/SAFE_NO_OP.

    Args:
        schedule: Loaded ScheduleORM row in the active transaction.
        occurrence: Completed ScheduledOccurrenceORM row.
        result_summary: Persisted completion summary text, or None.
    Return:
        True when a scout miss was recorded, False otherwise.
    """
    if not is_forced_full_audit_prompt(prompt_text=occurrence.prompt_text):
        return False
    normalized = (result_summary or "").upper()
    if any(token.value in normalized for token in ScheduleTier0CompletionTokenEnum):
        return False
    schedule.tier0_scout_miss_count += 1
    return True
