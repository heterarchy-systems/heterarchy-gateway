"""Bounded IANA timezone and five-field cron calculations for Console schedules."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.console.exceptions.console_exceptions import console_invalid_error
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleBudgetEnum

_CRON_FIELDS: tuple[tuple[int, int], ...] = (
    (0, 59),
    (0, 23),
    (1, 31),
    (1, 12),
    (0, 7),
)


def _parse_cron_field(*, field_spec: str, minimum: int, maximum: int) -> tuple[set[int], bool]:
    """Parse one standard cron field with lists, ranges, steps, or a wildcard."""
    values: set[int] = set()
    wildcard = field_spec == "*" or field_spec == "*/1"
    for part in field_spec.split(","):
        base, separator, raw_step = part.partition("/")
        step = int(raw_step) if separator else 1
        if step < 1:
            raise ValueError("cron step must be positive")
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            left, right = base.split("-", 1)
            start, end = int(left), int(right)
        else:
            start = int(base)
            end = maximum if separator else start
        if start < minimum or end > maximum or start > end:
            raise ValueError("cron field value is outside its supported range")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValueError("cron field must select at least one value")
    if maximum == 7 and 7 in values:
        values.remove(7)
        values.add(0)
    result = (values, wildcard)
    return result


def validate_cron_expression(*, expression: str) -> None:
    """Validate one five-field cron expression without accepting vendor extensions."""
    fields = expression.split()
    if len(fields) != len(_CRON_FIELDS):
        raise ValueError("cron expression must contain five fields")
    try:
        for field_spec, (minimum, maximum) in zip(fields, _CRON_FIELDS, strict=True):
            _parse_cron_field(field_spec=field_spec, minimum=minimum, maximum=maximum)
    except ValueError as error:
        raise ValueError(f"invalid cron expression: {error}") from error


def next_cron_run_at_ms(*, expression: str, timezone: str, after_ms: int) -> int:
    """Find the first local cron minute strictly after a UTC epoch instant.

    Ambiguous fall-back minutes run once at their earlier offset. Nonexistent spring-forward
    minutes are skipped. Long downtime is coalesced by callers by scheduling after current time.
    """
    validate_cron_expression(expression=expression)
    zone = ZoneInfo(timezone)
    fields = expression.split()
    minute_values, _ = _parse_cron_field(field_spec=fields[0], minimum=0, maximum=59)
    hour_values, _ = _parse_cron_field(field_spec=fields[1], minimum=0, maximum=23)
    day_values, day_wildcard = _parse_cron_field(field_spec=fields[2], minimum=1, maximum=31)
    month_values, _ = _parse_cron_field(field_spec=fields[3], minimum=1, maximum=12)
    weekday_values, weekday_wildcard = _parse_cron_field(field_spec=fields[4], minimum=0, maximum=7)
    after = datetime.fromtimestamp(after_ms / 1000, UTC)
    local_after = after.astimezone(zone)
    first_date = local_after.date()

    for day_offset in range(int(ScheduleBudgetEnum.CRON_SEARCH_DAYS) + 1):
        candidate_date = first_date + timedelta(days=day_offset)
        if candidate_date.month not in month_values:
            continue
        cron_weekday = (candidate_date.weekday() + 1) % 7
        day_matches = candidate_date.day in day_values
        weekday_matches = cron_weekday in weekday_values
        if not day_wildcard and not weekday_wildcard:
            if not (day_matches or weekday_matches):
                continue
        elif not day_matches or not weekday_matches:
            continue

        for hour_value in sorted(hour_values):
            for minute_value in sorted(minute_values):
                wall_time = datetime.combine(candidate_date, time(hour_value, minute_value))
                candidate = wall_time.replace(tzinfo=zone, fold=0)
                round_trip = candidate.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
                if round_trip != wall_time:
                    continue
                run_at_ms = int(candidate.timestamp() * 1000)
                if run_at_ms > after_ms:
                    return run_at_ms
    raise console_invalid_error(
        message="cron expression has no occurrence within the supported horizon"
    )


def next_schedule_run_at_ms(
    *,
    kind: str,
    run_at_ms: int | None,
    cron_expression: str | None,
    timezone: str,
    after_ms: int,
) -> int | None:
    """Resolve the next due instant for one validated trigger snapshot."""
    if kind == "once":
        return run_at_ms
    if kind == "cron" and cron_expression is not None:
        return next_cron_run_at_ms(
            expression=cron_expression,
            timezone=timezone,
            after_ms=after_ms,
        )
    raise console_invalid_error("schedule trigger configuration is invalid")
