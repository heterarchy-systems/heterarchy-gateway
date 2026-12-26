"""CLI quota normalization and Redis-cached quota proxy helpers."""

import logging

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.runtime.console_runtime_settings_app import (
    fetch_cached_cli_model,
    load_cli_paths,
)
from app.console.schema.cli.console_cli_schema import (
    AntigravityQuotas,
    ClaudeQuotas,
    CliQuotasResponse,
    CliRateLimitDetail,
    CodexQuotaWindow,
)
from app.console.utils import cli_utils
from app.console.utils.json_field_utils import as_json_object
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_cli_enums import (
    CliCacheBudgetEnum,
    CliCacheKeyEnum,
    CliErrorCodeEnum,
    CliQuotaIssueEnum,
    RunnerCliQuotaStateEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CliQuotaStateEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success


def _runner_path_params(*, configured: dict[str, str]) -> dict[str, str] | None:
    """Build optional codex_path/agy_path/claude_path query parameters for Runner endpoints.

    Args:
        configured: Persisted HubMetaORM CLI overrides keyed by tool.
    Return:
        Query parameter dictionary when any override is stored, else None.
    """
    params = {
        f"{tool}_path": path
        for tool, path in configured.items()
        if tool in cli_utils.CLI_BINARY_NAMES and path
    }
    result = params if params else None
    return result


def _unavailable_cli_quotas() -> CliQuotasResponse:
    """Construct an unavailable CliQuotasResponse when Runner is unreachable or failed.

    Args:
        None.
    Return:
        Degraded CliQuotasResponse matching public Gateway -> Page schema.
    """
    result = CliQuotasResponse(
        codex_state=CliQuotaStateEnum.UNAVAILABLE,
        primary=None,
        secondary=None,
        antigravity=AntigravityQuotas(
            state=CliQuotaStateEnum.UNAVAILABLE,
            windows=[],
            observed_at_ms=None,
            rate_limit=None,
            error_code=None,
            issue=CliQuotaIssueEnum.ERROR,
        ),
        claude=ClaudeQuotas(
            state=CliQuotaStateEnum.UNAVAILABLE,
            windows=[],
            observed_at_ms=None,
            rate_limit=None,
            error_code=None,
            issue=CliQuotaIssueEnum.ERROR,
        ),
        codex_observed_at_ms=None,
        codex_account_observed_at_ms=None,
        codex_rate_limit=None,
        codex_error_code=None,
        codex_issue=CliQuotaIssueEnum.ERROR,
        observed_at_ms=None,
    )
    return result


_LOGGER = logging.getLogger(__name__)


def _normalize_quota_window(*, value: JsonValue) -> JsonValue:
    """Supply explicit nearing_exhaustion=False when an older Runner omits the flag.

    Args:
        value: Raw decoded JSON value for one quota window.
    Return:
        Window object with an explicit nearing_exhaustion key, or original value if not a dict.
    """
    window = as_json_object(value=value)
    if window is None or "nearing_exhaustion" in window:
        return value
    normalized: dict[str, JsonValue] = dict(window)
    normalized["nearing_exhaustion"] = False
    result: JsonValue = normalized
    return result


def _normalize_quota_section(*, value: JsonValue) -> JsonValue:
    """Normalize every window entry inside an Antigravity or Claude quota section.

    Args:
        value: Raw decoded JSON value for a provider quota section.
    Return:
        Normalized section dict with window defaults filled, or original value if non-object.
    """
    section = as_json_object(value=value)
    if section is None:
        return value
    raw_windows = section.get("windows")
    if not isinstance(raw_windows, list):
        return value
    normalized: dict[str, JsonValue] = dict(section)
    normalized["windows"] = [_normalize_quota_window(value=item) for item in raw_windows]
    result: JsonValue = normalized
    return result


def _normalize_runner_quota_state(
    *, value: JsonValue, has_windows: bool
) -> tuple[CliQuotaStateEnum, CliQuotaIssueEnum | None]:
    """Map Runner's extended provider state into Gateway's stable quota state and detail.

    Args:
        value: Raw Runner provider state.
        has_windows: Whether the provider supplied at least one numeric quota window.
    Return:
        Stable Gateway state and provider-local observation detail.
    """
    try:
        runner_state = RunnerCliQuotaStateEnum(value) if isinstance(value, str) else None
    except ValueError:
        runner_state = None
    if runner_state is None:
        return CliQuotaStateEnum.UNAVAILABLE, CliQuotaIssueEnum.INVALID
    if runner_state is RunnerCliQuotaStateEnum.NOT_CONFIGURED:
        state = CliQuotaStateEnum.NOT_CONFIGURED
        return (
            (state, None)
            if not has_windows
            else (CliQuotaStateEnum.UNAVAILABLE, CliQuotaIssueEnum.INVALID)
        )
    if runner_state is RunnerCliQuotaStateEnum.UNAVAILABLE:
        return (
            (CliQuotaStateEnum.UNAVAILABLE, None)
            if not has_windows
            else (
                CliQuotaStateEnum.UNAVAILABLE,
                CliQuotaIssueEnum.INVALID,
            )
        )
    if runner_state is RunnerCliQuotaStateEnum.AVAILABLE:
        return (
            (CliQuotaStateEnum.AVAILABLE, None)
            if has_windows
            else (
                CliQuotaStateEnum.UNAVAILABLE,
                CliQuotaIssueEnum.UNREPORTED,
            )
        )
    if runner_state is RunnerCliQuotaStateEnum.UNREPORTED:
        issue = CliQuotaIssueEnum.UNREPORTED
    elif runner_state is RunnerCliQuotaStateEnum.LIMITED:
        issue = CliQuotaIssueEnum.LIMITED
    elif runner_state is RunnerCliQuotaStateEnum.ERROR:
        issue = CliQuotaIssueEnum.ERROR
    else:
        return CliQuotaStateEnum.UNAVAILABLE, CliQuotaIssueEnum.INVALID
    state = CliQuotaStateEnum.AVAILABLE if has_windows else CliQuotaStateEnum.UNAVAILABLE
    return state, issue


def _unavailable_provider_quotas(*, issue: CliQuotaIssueEnum) -> JsonValue:
    """Construct one provider-local unavailable result without inventing observations.

    Args:
        issue: Reason this provider's data could not be reported.
    Return:
        Complete provider result accepted by the public quota schema.
    """
    result: JsonValue = {
        "state": CliQuotaStateEnum.UNAVAILABLE.value,
        "windows": [],
        "observed_at_ms": None,
        "rate_limit": None,
        "error_code": None,
        "issue": issue.value,
    }
    return result


def _normalize_rate_limit_detail(*, value: JsonValue) -> JsonValue:
    """Fill nullable rate-limit detail keys omitted by Runner's compact JSON representation.

    Args:
        value: Raw provider rate-limit detail.
    Return:
        Complete nullable detail payload, or the original malformed value for local rejection.
    """
    detail = as_json_object(value=value)
    if detail is None:
        return value
    normalized: dict[str, JsonValue] = dict(detail)
    for key in ("retry_after_sec", "resets_at_sec", "window_kind"):
        normalized.setdefault(key, None)
    result: JsonValue = normalized
    return result


def _normalize_provider_quota_section(
    *,
    value: JsonValue,
    model_type: type[AntigravityQuotas] | type[ClaudeQuotas],
) -> JsonValue:
    """Validate one nested Runner provider independently of sibling providers.

    Args:
        value: Raw Antigravity or Claude quota section.
        model_type: Public schema for the selected provider.
    Return:
        Normalized provider payload with local issue state when invalid or unreported.
    """
    section = as_json_object(value=value)
    if section is None:
        return _unavailable_provider_quotas(issue=CliQuotaIssueEnum.UNREPORTED)
    normalized_value = _normalize_quota_section(value=value)
    normalized = as_json_object(value=normalized_value)
    if normalized is None:
        return _unavailable_provider_quotas(issue=CliQuotaIssueEnum.INVALID)
    raw_windows = normalized.get("windows")
    if not isinstance(raw_windows, list):
        return _unavailable_provider_quotas(issue=CliQuotaIssueEnum.INVALID)
    state, issue = _normalize_runner_quota_state(
        value=normalized.get("state"),
        has_windows=bool(raw_windows),
    )
    normalized["state"] = state.value
    normalized["observed_at_ms"] = section.get("observed_at_ms")
    normalized["rate_limit"] = _normalize_rate_limit_detail(value=section.get("rate_limit"))
    normalized["error_code"] = section.get("error_code")
    normalized["issue"] = issue.value if issue is not None else None
    if issue is CliQuotaIssueEnum.INVALID:
        invalid_windows: list[JsonValue] = []
        normalized["windows"] = invalid_windows
    try:
        if model_type is AntigravityQuotas:
            validated: AntigravityQuotas | ClaudeQuotas = AntigravityQuotas.model_validate(
                normalized
            )
        else:
            validated = ClaudeQuotas.model_validate(normalized)
    except ValidationError:
        return _unavailable_provider_quotas(issue=CliQuotaIssueEnum.INVALID)
    result: JsonValue = validated.model_dump(mode="json")
    return result


def _normalize_codex_quota_section(*, payload: dict[str, JsonValue]) -> None:
    """Validate Codex quota data and passive telemetry without invalidating other providers.

    Args:
        payload: Mutable top-level Runner quota payload.
    Return:
        None. Codex fields are replaced with the stable Gateway representation.
    """
    primary_value = _normalize_quota_window(value=payload.get("primary"))
    secondary_value = _normalize_quota_window(value=payload.get("secondary"))
    try:
        primary = None if primary_value is None else CodexQuotaWindow.model_validate(primary_value)
        secondary = (
            None if secondary_value is None else CodexQuotaWindow.model_validate(secondary_value)
        )
        rate_limit_value = _normalize_rate_limit_detail(value=payload.get("codex_rate_limit"))
        rate_limit = (
            None
            if rate_limit_value is None
            else CliRateLimitDetail.model_validate(rate_limit_value)
        )
        error_code_value = payload.get("codex_error_code")
        error_code = None if error_code_value is None else CliErrorCodeEnum(error_code_value)
        observed_at_value = payload.get("codex_observed_at_ms")
        account_observed_at_value = payload.get("codex_account_observed_at_ms")
        if observed_at_value is not None and (
            not isinstance(observed_at_value, int)
            or isinstance(observed_at_value, bool)
            or observed_at_value < 0
            or observed_at_value > 253_402_300_799_000
        ):
            raise ValueError("invalid Codex observation time")
        if account_observed_at_value is not None and (
            not isinstance(account_observed_at_value, int)
            or isinstance(account_observed_at_value, bool)
            or account_observed_at_value < 0
            or account_observed_at_value > 253_402_300_799_000
        ):
            raise ValueError("invalid Codex account observation time")
    except ValidationError, ValueError, TypeError:
        payload.update(
            {
                "codex_state": CliQuotaStateEnum.UNAVAILABLE.value,
                "primary": None,
                "secondary": None,
                "codex_observed_at_ms": None,
                "codex_account_observed_at_ms": None,
                "codex_rate_limit": None,
                "codex_error_code": None,
                "codex_issue": CliQuotaIssueEnum.INVALID.value,
            }
        )
        return
    has_windows = primary is not None or secondary is not None
    state, issue = _normalize_runner_quota_state(
        value=payload.get("codex_state"),
        has_windows=has_windows,
    )
    payload.update(
        {
            "codex_state": state.value,
            "primary": None if primary is None else primary.model_dump(mode="json"),
            "secondary": None if secondary is None else secondary.model_dump(mode="json"),
            "codex_observed_at_ms": observed_at_value,
            "codex_account_observed_at_ms": account_observed_at_value,
            "codex_rate_limit": None if rate_limit is None else rate_limit.model_dump(mode="json"),
            "codex_error_code": None if error_code is None else error_code.value,
            "codex_issue": None if issue is None else issue.value,
        }
    )


def _normalize_cli_quotas_payload(*, payload: JsonValue) -> JsonValue:
    """Fill explicit roll-forward fields omitted by older Runner quota snapshots.

    Args:
        payload: Raw decoded JSON value from Runner GET /v1/cli/quotas.
    Return:
        Normalized payload safe for StrictSchemaModel validation without implicit defaults.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return payload
    normalized: dict[str, JsonValue] = dict(obj)
    for window_key in ("primary", "secondary"):
        normalized.setdefault(window_key, None)
    _normalize_codex_quota_section(payload=normalized)
    normalized["antigravity"] = _normalize_provider_quota_section(
        value=normalized.get("antigravity"),
        model_type=AntigravityQuotas,
    )
    claude_value = normalized.get("claude")
    normalized["claude"] = (
        None
        if claude_value is None
        else _normalize_provider_quota_section(
            value=claude_value,
            model_type=ClaudeQuotas,
        )
    )
    normalized.setdefault("observed_at_ms", None)
    normalized.setdefault("codex_observed_at_ms", None)
    normalized.setdefault("codex_account_observed_at_ms", None)
    normalized.setdefault("codex_rate_limit", None)
    normalized.setdefault("codex_error_code", None)
    normalized.setdefault("codex_issue", None)
    result: JsonValue = normalized
    return result


async def _fetch_live_cli_quotas(
    *,
    configured: dict[str, str],
    runner_calling: RunnerCalling,
) -> tuple[CliQuotasResponse, bool]:
    """Fetch live CLI subscription quotas from Runner and flag cacheable 2xx responses.

    Args:
        configured: Registered CLI binary path overrides.
        runner_calling: Shared heterarchy-runner caller.
    Return:
        Tuple ``(quotas, cacheable)`` where ``cacheable`` is False for upstream error fallbacks.
    """
    try:
        exchange = await runner_calling.read_cli_quotas(
            params=_runner_path_params(configured=configured),
        )
    except BaseExcept:
        return _unavailable_cli_quotas(), False
    if not is_http_2xx_success(status_code=exchange.status_code):
        return _unavailable_cli_quotas(), False
    try:
        normalized_payload = _normalize_cli_quotas_payload(payload=exchange.payload)
        result = CliQuotasResponse.model_validate(normalized_payload)
    except ValidationError as error:
        _LOGGER.warning(
            "Runner CLI quotas payload failed schema validation (%d errors): %s",
            error.error_count(),
            "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['type']}"
                for item in error.errors()[:5]
            ),
        )
        return _unavailable_cli_quotas(), False
    return result, True


async def _read_cached_cli_quotas(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    cache_store: RedisCacheStore,
) -> CliQuotasResponse:
    """Load configured CLI paths, release read txn, and read quotas via Redis single-flight cache.

    Args:
        session: Open async console database session.
        runner_calling: Pooled heterarchy-runner caller.
        cache_store: Shared Redis cache store.
    Return:
        Validated CliQuotasResponse from cache or Runner.
    """
    configured = await load_cli_paths(session=session)
    await session.rollback()

    async def _compute_quotas() -> tuple[CliQuotasResponse, bool]:
        return await _fetch_live_cli_quotas(
            configured=configured,
            runner_calling=runner_calling,
        )

    return await fetch_cached_cli_model(
        cache_store=cache_store,
        prefix=CliCacheKeyEnum.QUOTAS_PREFIX,
        configured=configured,
        excluded_build_root=None,
        enabled_map=None,
        model_type=CliQuotasResponse,
        ttl_seconds=int(CliCacheBudgetEnum.QUOTAS_TTL_SECONDS),
        lock_ttl_ms=int(CliCacheBudgetEnum.QUOTAS_LOCK_TTL_MS),
        wait_budget_ms=int(CliCacheBudgetEnum.QUOTAS_WAIT_BUDGET_MS),
        compute=_compute_quotas,
    )
