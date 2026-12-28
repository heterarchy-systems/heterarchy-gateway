"""Schedule liveness evaluation, safe-mode prompt guards, circuit breaker, and dead-man switch."""

from __future__ import annotations

import functools
import itertools
import logging
import re
from uuid import uuid4

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import OrganizationCeoMessageORM, ScheduleORM
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.hub.console_schedule_schema import (
    SCHEDULE_TRIGGER_ADAPTER,
    ScheduleCronTrigger,
    ScheduleTrigger,
)
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CeoChatMessageRoleEnum,
    ScheduleApprovalStateEnum,
    ScheduleLivenessPromptTagEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleProviderUnavailableTokenEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import SettlementQualityEnum

_LOGGER = logging.getLogger(__name__)
_HTTP_STATUS_PATTERN = re.compile(
    r"\b(?:HTTP(?:\s+status)?\s*[:=]?\s*|status(?:[_ ]code)?\s*[:=]\s*)(\d{3})\b",
    re.IGNORECASE,
)


@functools.lru_cache(maxsize=256)
def compute_min_cron_interval_seconds(
    *,
    expression: str,
    timezone: str,
    reference_ms: int | None,
) -> int:
    """Compute the tightest positive gap in seconds across consecutive cron firings.

    Args:
        expression: Five-field cron expression.
        timezone: Validated IANA timezone string.
        reference_ms: Optional UTC epoch baseline in milliseconds.
    Return:
        Minimum positive firing interval in seconds (at least 60s).
    """
    cursor_ms = reference_ms if reference_ms is not None else 1_767_225_600_000
    timestamps: list[int] = []
    for _index in range(16):
        try:
            next_ms = next_cron_run_at_ms(
                expression=expression,
                timezone=timezone,
                after_ms=cursor_ms,
            )
        except HTTPException, ValueError:
            break
        timestamps.append(next_ms)
        cursor_ms = next_ms
    gaps_seconds = [
        (later - earlier) // 1000
        for earlier, later in itertools.pairwise(timestamps)
        if later > earlier
    ]
    if not gaps_seconds:
        return 86_400 * 365
    return max(60, min(gaps_seconds))


def validate_max_tick_duration(
    *,
    trigger: ScheduleTrigger,
    max_tick_duration_seconds: int | None,
) -> None:
    """Validate optional per-tick runtime cap against 85% of minimum cron cadence.

    Args:
        trigger: Validated once or cron ScheduleTrigger.
        max_tick_duration_seconds: Optional caller-specified per-tick runtime cap in seconds.
    Return:
        None when valid; raises HTTP 400/422 console_invalid_error otherwise.
    """
    if max_tick_duration_seconds is None:
        return
    if max_tick_duration_seconds < 1:
        raise console_invalid_error(message="max_tick_duration_seconds must be at least 1 second")
    if trigger.kind != "cron":
        return
    min_interval_seconds = compute_min_cron_interval_seconds(
        expression=trigger.cron_expression,
        timezone=trigger.timezone,
        reference_ms=None,
    )
    cap_seconds = max(1, int(min_interval_seconds * 0.85))
    if max_tick_duration_seconds > cap_seconds:
        raise console_invalid_error(
            message=(
                f"max_tick_duration_seconds ({max_tick_duration_seconds}s) exceeds "
                f"85% of minimum cron interval ({cap_seconds}s)"
            )
        )


def build_safe_mode_tick_prompt(*, base_text: str) -> str:
    """Wrap an execution prompt with the idempotent SAFE_MODE_TICK defensive guard.

    Args:
        base_text: Prompt, goal, or message text, with any prior summary already added.
    Return:
        Prompt text prefixed with SAFE_MODE_TICK defensive bounds.
    """
    stripped = base_text.strip()
    if stripped.startswith(ScheduleLivenessPromptTagEnum.SAFE_MODE_TICK.value):
        return base_text
    guard = (
        f"{ScheduleLivenessPromptTagEnum.SAFE_MODE_TICK.value} A previous scheduled occurrence is parked awaiting human/CEO review. "
        "Execute ONLY defensive checks and REDUCING or NEUTRAL risk-mitigating actions "
        "(zero new risk-increasing or irreversible external writes/orders).\n\n"
    )
    return f"{guard}{base_text}"


def is_provider_unavailable_error(*, error: str | None) -> bool:
    """Determine whether an occurrence failure message reflects upstream provider outage/quota.

    Args:
        error: Normalized occurrence failure string or None.
    Return:
        True when the failure stems from external provider/quota unavailability.
    """
    if error is None or not error.strip():
        return False
    lowered = error.strip().lower()
    if any(token.value in lowered for token in ScheduleProviderUnavailableTokenEnum):
        return True
    unavailable_statuses = (
        status.HTTP_502_BAD_GATEWAY,
        status.HTTP_503_SERVICE_UNAVAILABLE,
        status.HTTP_504_GATEWAY_TIMEOUT,
    )
    return any(
        int(match.group(1)) in unavailable_statuses
        for match in _HTTP_STATUS_PATTERN.finditer(error)
    )


def apply_occurrence_liveness_outcome(
    *,
    schedule: ScheduleORM,
    target_status: str,
    error: str | None,
    settlement_quality: str | None,
    now_ms: int,
) -> None:
    """Update consecutive failure/degraded counters, healthy anchor, and circuit breaker state.

    Args:
        schedule: Loaded ScheduleORM row inside the current transaction.
        target_status: Committed ScheduleOccurrenceStatusEnum string value.
        error: Normalized occurrence error text if any.
        settlement_quality: Optional DAG SettlementQualityEnum string value.
        now_ms: Current UTC epoch milliseconds.
    """
    if target_status == ScheduleOccurrenceStatusEnum.COMPLETED.value:
        schedule.consecutive_failures = 0
        schedule.last_healthy_at_ms = now_ms
        schedule.deadman_alerted_at_ms = None
        if settlement_quality == SettlementQualityEnum.DEGRADED_PARTIAL_ROSTER.value:
            schedule.consecutive_degraded_count += 1
        else:
            schedule.consecutive_degraded_count = 0
    elif target_status in {
        ScheduleOccurrenceStatusEnum.FAILED.value,
        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
    }:
        if not is_provider_unavailable_error(error=error):
            schedule.consecutive_failures += 1
    else:
        return

    threshold = schedule.max_consecutive_failures
    if threshold > 0 and schedule.circuit_open_at_ms is None:
        tripped = (
            schedule.consecutive_failures >= threshold
            or schedule.consecutive_degraded_count >= threshold
        )
        if tripped:
            schedule.circuit_open_at_ms = now_ms


def evaluate_deadman_switch(
    *,
    schedule: ScheduleORM,
    trigger: ScheduleCronTrigger,
    now_ms: int,
) -> bool:
    """Return True when an active cron schedule breached 2x cadence without a healthy run.

    Args:
        schedule: ScheduleORM row under inspection.
        trigger: Parsed cron ScheduleCronTrigger.
        now_ms: Current UTC epoch milliseconds.
    Return:
        True when dead-man alert must be dispatched once for the current healthy anchor.
    """
    anchor_ms = (
        schedule.last_healthy_at_ms
        if schedule.last_healthy_at_ms is not None
        else schedule.created_at_ms
    )
    min_interval_seconds = compute_min_cron_interval_seconds(
        expression=trigger.cron_expression,
        timezone=trigger.timezone,
        reference_ms=anchor_ms,
    )
    threshold_ms = 2 * min_interval_seconds * 1000
    if now_ms - anchor_ms < threshold_ms:
        return False
    alerted_at_ms = schedule.deadman_alerted_at_ms
    if alerted_at_ms is not None and alerted_at_ms >= anchor_ms:
        return False
    return True


async def dispatch_deadman_alert(
    *,
    session: AsyncSession,
    schedule: ScheduleORM,
    now_ms: int,
    min_interval_seconds: int,
) -> None:
    """Record a single dead-man switch alert log and notify the bound Organization CEO room.

    Args:
        session: Open async console database session.
        schedule: ScheduleORM row breaching dead-man threshold.
        now_ms: Current UTC epoch milliseconds.
        min_interval_seconds: Minimum cadence interval in seconds for context.
    """
    anchor_ms = (
        schedule.last_healthy_at_ms
        if schedule.last_healthy_at_ms is not None
        else schedule.created_at_ms
    )
    elapsed_seconds = max(0, (now_ms - anchor_ms) // 1000)
    alert_text = (
        f"[DEADMAN_SWITCH] Schedule '{schedule.title}' ({schedule.schedule_id}) has recorded "
        f"zero healthy completions for {elapsed_seconds}s "
        f"(>= 2x min cron cadence {min_interval_seconds}s). "
        f"last_run_status={schedule.last_run_status or 'none'}."
    )
    _LOGGER.warning("%s", alert_text)
    schedule.deadman_alerted_at_ms = now_ms
    org_id = schedule.organization_id
    if org_id is not None and org_id.strip():
        session.add(
            OrganizationCeoMessageORM(
                message_id=f"msg-{uuid4().hex}",
                organization_id=org_id.strip(),
                role=CeoChatMessageRoleEnum.ASSISTANT.value,
                content=alert_text,
                author_label="Dead-Man Switch",
                model_receipt=None,
                created_at_ms=now_ms,
            )
        )


async def scan_deadman_switches(*, database: ConsoleDatabase, now_ms: int) -> int:
    """Evaluate active approved cron schedules for dead-man silence and dispatch alerts once.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        now_ms: Current UTC epoch milliseconds.
    Return:
        Count of newly dispatched dead-man alerts.
    """
    alerted = 0
    async with database.create_session() as session:
        schedules = list(
            await session.scalars(
                select(ScheduleORM).where(
                    ScheduleORM.enabled.is_(True),
                    ScheduleORM.approval_state == ScheduleApprovalStateEnum.APPROVED.value,
                    ScheduleORM.trigger_json.is_not(None),
                )
            )
        )
        for schedule in schedules:
            if schedule.trigger_json is None:
                continue
            try:
                trigger = SCHEDULE_TRIGGER_ADAPTER.validate_json(schedule.trigger_json)
            except ValidationError, ValueError:
                continue
            if trigger.kind != "cron":
                continue
            if not evaluate_deadman_switch(schedule=schedule, trigger=trigger, now_ms=now_ms):
                continue
            anchor_ms = (
                schedule.last_healthy_at_ms
                if schedule.last_healthy_at_ms is not None
                else schedule.created_at_ms
            )
            min_interval_seconds = compute_min_cron_interval_seconds(
                expression=trigger.cron_expression,
                timezone=trigger.timezone,
                reference_ms=anchor_ms,
            )
            await dispatch_deadman_alert(
                session=session,
                schedule=schedule,
                now_ms=now_ms,
                min_interval_seconds=min_interval_seconds,
            )
            alerted += 1
        if alerted > 0:
            await session.commit()
    return alerted
