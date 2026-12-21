"""CLI connection registry: PostgreSQL ORM persistence, Runner detection/quotas, and Orchestration sync."""

import logging
from collections.abc import Sequence
from pathlib import Path

from fastapi import status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    OrchestrationCliConfigWireDict,
    RunnerMcpServerWireDict,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    load_runner_sync_mcp_servers,
    runner_mcp_config_matches,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    bump_cli_cache_generation,
    fetch_cached_cli_model,
    load_cli_enabled_map,
    load_cli_paths,
    load_stored_excluded_build_root,
)
from app.console.database.console_hub_orm import HubMetaORM
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_invalid_error,
)
from app.console.schema.cli.console_cli_schema import (
    AntigravityQuotas,
    ClaudeQuotas,
    CliQuotasResponse,
    CliRateLimitDetail,
    CliSettingsResponse,
    CliToolStatus,
    CodexQuotaWindow,
    UpdateCliEnabledRequest,
    UpdateCliPathRequest,
)
from app.console.utils import cli_utils
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_cli_enums import (
    CliCacheBudgetEnum,
    CliCacheKeyEnum,
    CliErrorCodeEnum,
    CliQuotaIssueEnum,
    RunnerCliQuotaStateEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CliLoginStateEnum,
    CliQuotaStateEnum,
    CliResolutionSourceEnum,
    ConsoleCliBudgetEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import validate_json_object
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)


async def save_cli_path(*, session: AsyncSession, tool: str, path: str | None) -> None:
    """Persist or clear one registered CLI path.

    Args:
        session: Open async console database session.
        tool: Tool key.
        path: Absolute executable path, or None to clear.
    Return:
        None.
    """
    key = f"{cli_utils.META_KEY_PREFIX}{tool}"
    existing = await session.get(HubMetaORM, key)
    if path is None:
        if existing is not None:
            await session.delete(existing)
            await session.commit()
        return
    if existing is None:
        session.add(HubMetaORM(key=key, value=path))
    else:
        existing.value = path
    await session.commit()


def validate_cli_path_update(
    request: UpdateCliPathRequest,
    *,
    extra_forbidden_root: str | None = None,
) -> str | None:
    """Validate a CLI path registration request without executing the binary.

    Args:
        request: Registration request.
        extra_forbidden_root: Optional DB-persisted excluded build root path.
    Return:
        Normalized absolute path, or None when the registration is cleared.
    Raises:
        ValueError: Unknown tool, relative/forbidden path, or unusable binary.
    """
    if request.tool not in cli_utils.CLI_BINARY_NAMES:
        raise ValueError(f"unknown CLI tool: {request.tool}")
    raw = (request.path or "").strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("CLI path must be absolute")
    resolved = candidate.resolve()
    if cli_utils.is_under_forbidden_build_root(
        path=candidate, extra_root=extra_forbidden_root
    ) or cli_utils.is_under_forbidden_build_root(path=resolved, extra_root=extra_forbidden_root):
        raise ValueError("CLI path must not be under an excluded build root")
    if not resolved.is_file():
        raise ValueError(f"not a file: {resolved}")
    if not cli_utils.is_runnable_file(path=resolved):
        raise ValueError(f"not an executable file: {resolved}")
    if not cli_utils.looks_like_native_or_script(path=resolved):
        raise ValueError(f"not a native binary or script: {resolved}")
    return str(candidate)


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


def _runner_settings_params(
    *,
    configured: dict[str, str],
    excluded_build_root: str | None,
) -> dict[str, str]:
    """Build explicit Runner GET /v1/cli/settings query params without mutating Runner config.

    Args:
        configured: Persisted HubMetaORM CLI overrides keyed by tool.
        excluded_build_root: Persisted excluded build root path from HubMetaORM, if any.
    Return:
        Query parameter mapping passing empty strings for unconfigured tools so Runner
        auto-discovers from PATH instead of inheriting Orchestration-synced paths.
    """
    params = {f"{tool}_path": configured.get(tool, "") for tool in cli_utils.CLI_BINARY_NAMES}
    if excluded_build_root is not None:
        params["excluded_build_root"] = excluded_build_root
    return params


async def save_cli_enabled(*, session: AsyncSession, tool: str, enabled: bool) -> None:
    """Persist one CLI tool's enabled boolean in HubMetaORM.

    Args:
        session: Open async console database session.
        tool: Validated CLI tool key (codex, agy, or claude).
        enabled: Whether this CLI tool is enabled.
    Return:
        None.
    """
    key = f"{cli_utils.CLI_ENABLED_META_KEY_PREFIX}{tool}"
    serialized = "true" if enabled else "false"
    existing = await session.get(HubMetaORM, key)
    if existing is None:
        session.add(HubMetaORM(key=key, value=serialized))
    else:
        existing.value = serialized
    await session.commit()


def _validate_cli_enabled_update(
    *,
    request: UpdateCliEnabledRequest,
    current_enabled: dict[str, bool],
) -> str:
    """Validate CLI tool key and ensure at least one CLI tool remains enabled.

    Args:
        request: Incoming CLI enable/disable update request.
        current_enabled: Currently persisted per-CLI enabled flags.
    Return:
        Normalized CLI tool key.
    Raises:
        HTTPException: 400 when tool is unknown or disabling it leaves zero enabled tools.
    """
    normalized_tool = request.tool.strip().lower()
    if normalized_tool not in cli_utils.CLI_BINARY_NAMES:
        raise console_bad_request_error(message=f"unknown CLI tool: {request.tool}")
    next_enabled = {**current_enabled, normalized_tool: request.enabled}
    if not any(next_enabled.values()):
        raise console_bad_request_error(
            message="At least one CLI tool (codex, agy, or claude) must remain enabled."
        )
    return normalized_tool


def _unavailable_cli_settings(
    *,
    configured: dict[str, str],
    enabled_map: dict[str, bool],
    runner_note: str,
) -> CliSettingsResponse:
    """Build a degraded CliSettingsResponse when heterarchy-runner cannot be reached.

    Args:
        configured: User-registered paths stored in Gateway DB.
        enabled_map: Persisted per-CLI enabled flags stored in Gateway DB.
        runner_note: Human-readable Runner diagnostic note.
    Return:
        Graceful CliSettingsResponse preserving DB-registered paths and enabled flags.
    """
    tools: list[CliToolStatus] = []
    for tool in cli_utils.CLI_BINARY_NAMES:
        configured_path = configured.get(tool)
        tools.append(
            CliToolStatus(
                tool=tool,
                display_name=cli_utils.CLI_DISPLAY_NAMES[tool],
                configured_path=configured_path,
                effective_path=None,
                source=CliResolutionSourceEnum.NOT_FOUND.value,
                detected_candidates=[],
                executable_valid=False,
                version=None,
                login_state=CliLoginStateEnum.UNKNOWN.value,
                login_detail="heterarchy-runner 데몬에 연결하지 못해 CLI 상태를 확인하지 못했습니다.",
                json_stream_mode=cli_utils.CLI_JSON_MODES[tool],
                notes=[runner_note],
                enabled=enabled_map.get(tool, True),
            )
        )
    result = CliSettingsResponse(tools=tools, detected_at_ms=now_epoch_ms())
    return result


def _runner_bad_request_detail(*, payload: JsonValue) -> str:
    """Extract diagnostic message from a Runner 400 error body.

    Args:
        payload: Decoded JSON response body from Runner.
    Return:
        Human-readable validation failure detail.
    """
    obj = as_json_object(value=payload)
    message = optional_non_empty_str(value=obj.get("message")) if obj is not None else None
    if message is not None:
        return message
    fallback = "Invalid CLI executable path rejected by heterarchy-runner"
    return fallback


async def _push_runner_cli_config(
    *,
    configured: dict[str, str],
    excluded_build_root: str | None,
    runner_calling: RunnerCalling,
    mcp_servers: Sequence[RunnerMcpServerWireDict] | None = None,
) -> str | None:
    """Push DB-stored CLI binary overrides and MCP servers to Runner PUT /v1/cli/config.

    Args:
        configured: Registered CLI path mapping loaded from HubMetaORM.
        excluded_build_root: Persisted excluded build root path from HubMetaORM, if any.
        runner_calling: Shared heterarchy-runner caller.
        mcp_servers: Optional Runner-eligible persisted MCP server registrations.
    Return:
        Optional non-fatal Runner sync note, or None when clean.
    Raises:
        HTTPException: When Runner explicitly rejects an override path with 400.
    """
    put_body = build_runner_cli_config_body(
        configured=configured,
        excluded_build_root=excluded_build_root,
        mcp_servers=mcp_servers,
        include_empty_mcp_servers=mcp_servers is not None,
    )
    try:
        exchange = await runner_calling.update_cli_config(body=validate_json_object(value=put_body))
    except BaseExcept as error:
        return f"Runner 동기화: unreachable ({error.code})"
    if exchange.status_code == status.HTTP_400_BAD_REQUEST:
        raise console_invalid_error(message=_runner_bad_request_detail(payload=exchange.payload))
    if not is_http_2xx_success(status_code=exchange.status_code):
        return f"Runner 설정 동기화: HTTP {exchange.status_code}"
    if mcp_servers is not None and not runner_mcp_config_matches(
        expected=[validate_json_object(value=item) for item in mcp_servers],
        payload=exchange.payload,
    ):
        return "Runner MCP 동기화: 저장된 설정과 적용된 설정이 다릅니다"
    return None


async def _fetch_runner_cli_settings(
    *,
    configured: dict[str, str],
    enabled_map: dict[str, bool],
    excluded_build_root: str | None,
    runner_calling: RunnerCalling,
    push_config: bool = False,
    mcp_servers: Sequence[RunnerMcpServerWireDict] | None = None,
) -> tuple[CliSettingsResponse, bool]:
    """Probe Runner live CLI detection snapshot, pushing config overrides only when requested.

    Args:
        configured: Persisted HubMetaORM CLI path overrides.
        enabled_map: Persisted HubMetaORM per-CLI enabled flags.
        excluded_build_root: Persisted excluded build root path from HubMetaORM, if any.
        runner_calling: Shared heterarchy-runner caller.
        push_config: When True, push overrides to Runner PUT /v1/cli/config before probing.
        mcp_servers: Optional Runner-eligible persisted MCP server registrations.
    Return:
        Tuple ``(snapshot, runner_clean)`` where ``runner_clean`` is True only on clean 2xx sync.
    """
    sync_note = (
        await _push_runner_cli_config(
            configured=configured,
            excluded_build_root=excluded_build_root,
            runner_calling=runner_calling,
            mcp_servers=mcp_servers,
        )
        if push_config
        else None
    )
    try:
        exchange = await runner_calling.read_cli_settings(
            params=_runner_settings_params(
                configured=configured,
                excluded_build_root=excluded_build_root,
            ),
        )
    except BaseExcept as error:
        fallback = _unavailable_cli_settings(
            configured=configured,
            enabled_map=enabled_map,
            runner_note=sync_note or f"Runner 동기화: unreachable ({error.code})",
        )
        return fallback, False
    if not is_http_2xx_success(status_code=exchange.status_code):
        http_fallback = _unavailable_cli_settings(
            configured=configured,
            enabled_map=enabled_map,
            runner_note=sync_note or f"Runner 조회: HTTP {exchange.status_code}",
        )
        return http_fallback, False
    try:
        parsed_snapshot = CliSettingsResponse.model_validate(exchange.payload)
    except ValidationError:
        invalid_fallback = _unavailable_cli_settings(
            configured=configured,
            enabled_map=enabled_map,
            runner_note=sync_note or "Runner 조회: invalid response payload",
        )
        return invalid_fallback, False
    snapshot = cli_utils.apply_cli_enabled_flags(
        snapshot=parsed_snapshot,
        enabled_map=enabled_map,
    )
    if sync_note is not None:
        noted = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
        return noted, False
    return snapshot, True


def _optional_bool_default_true(*, value: JsonValue) -> bool:
    """Decode an optional boolean JSON field, defaulting omitted/non-bool values to True.

    Args:
        value: Raw JSON value from Orchestration GET /internal/v1/cli-config.
    Return:
        Boolean value when explicitly boolean, else True for legacy/mock compatibility.
    """
    result = value if isinstance(value, bool) else True
    return result


def _orchestration_cli_config_matches(
    *,
    payload: OrchestrationCliConfigWireDict,
    current: JsonValue,
) -> bool:
    """Check whether Orchestration's current /internal/v1/cli-config already matches payload.

    Args:
        payload: Desired Orchestration CLI configuration payload.
        current: Decoded JSON payload returned by GET /internal/v1/cli-config.
    Return:
        True when binaries, jsonStream, excludedBuildRoot, and enabled flags match.
    """
    obj = as_json_object(value=current)
    if obj is None or not isinstance(obj.get("jsonStream"), bool):
        return False
    observed = (
        optional_non_empty_str(value=obj.get("codexBinary")),
        optional_non_empty_str(value=obj.get("agyBinary")),
        optional_non_empty_str(value=obj.get("claudeBinary")),
        obj.get("jsonStream"),
        optional_non_empty_str(value=obj.get("excludedBuildRoot")),
        _optional_bool_default_true(value=obj.get("codexEnabled")),
        _optional_bool_default_true(value=obj.get("agyEnabled")),
        _optional_bool_default_true(value=obj.get("claudeEnabled")),
    )
    desired = (
        optional_non_empty_str(value=payload["codexBinary"]),
        optional_non_empty_str(value=payload["agyBinary"]),
        optional_non_empty_str(value=payload["claudeBinary"]),
        payload["jsonStream"],
        optional_non_empty_str(value=payload["excludedBuildRoot"]),
        payload["codexEnabled"],
        payload["agyEnabled"],
        payload["claudeEnabled"],
    )
    return observed == desired


async def _sync_orchestration_cli_config_checked(
    *,
    snapshot: CliSettingsResponse,
    enabled_map: dict[str, bool],
    orchestration_calling: OrchestrationCalling,
    excluded_build_root: str | None = None,
    force_put: bool = False,
) -> tuple[CliSettingsResponse, bool]:
    """Forward effective CLI paths and enabled flags to Orchestration and report sync health.

    Args:
        snapshot: Detected CLI tools snapshot.
        enabled_map: Persisted per-CLI enabled flags keyed by tool name.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        excluded_build_root: Optional persisted excluded build root path from HubMetaORM.
        force_put: When True, always push PUT /internal/v1/cli-config even if current matches.
    Return:
        Tuple ``(updated_snapshot, orchestration_clean)``.
    """
    if not orchestration_calling.authorization_present():
        sync_note = "Orchestration 동기화: skipped (operator token not configured)"
        skipped = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
        return skipped, False

    by_tool = {item.tool: item for item in snapshot.tools}
    codex_item = by_tool.get(ConsoleCliProviderEnum.CODEX.value)
    agy_item = by_tool.get(ConsoleCliProviderEnum.AGY.value)
    claude_item = by_tool.get(ConsoleCliProviderEnum.CLAUDE.value)
    payload = OrchestrationCliConfigWireDict(
        codexBinary=(codex_item.effective_path if codex_item is not None else None)
        or ConsoleCliProviderEnum.CODEX.value,
        agyBinary=(agy_item.effective_path if agy_item is not None else None)
        or ConsoleCliProviderEnum.AGY.value,
        claudeBinary=(claude_item.effective_path if claude_item is not None else None)
        or ConsoleCliProviderEnum.CLAUDE.value,
        jsonStream=True,
        excludedBuildRoot=excluded_build_root,
        codexEnabled=enabled_map.get(ConsoleCliProviderEnum.CODEX.value, True),
        agyEnabled=enabled_map.get(ConsoleCliProviderEnum.AGY.value, True),
        claudeEnabled=enabled_map.get(ConsoleCliProviderEnum.CLAUDE.value, True),
    )
    policy = UpstreamExchangePolicy(
        max_response_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes,
        max_request_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_request_bytes,
        timeout_seconds=ConsoleCliBudgetEnum.SYNC_TIMEOUT_MS / 1000.0,
        unbounded_read_timeout=False,
    )
    sync_note, clean = await _exchange_orchestration_cli_config(
        payload=payload,
        policy=policy,
        orchestration_calling=orchestration_calling,
        force_put=force_put,
    )
    result = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
    return result, clean


async def _exchange_orchestration_cli_config(
    *,
    payload: OrchestrationCliConfigWireDict,
    policy: UpstreamExchangePolicy,
    orchestration_calling: OrchestrationCalling,
    force_put: bool = False,
) -> tuple[str, bool]:
    """Synchronize Orchestration /internal/v1/cli-config, skipping redundant PUTs on read probes.

    Args:
        payload: CLI config body to synchronize.
        policy: Bounded HTTP exchange policy.
        orchestration_calling: Shared Orchestration upstream caller.
        force_put: When True, always issue PUT before readback GET (explicit config mutation).
    Return:
        Tuple ``(status_note, sync_clean)`` indicating whether readback verified ``jsonStream=true``.
    """
    try:
        if not force_put:
            current_res = await orchestration_calling.execute_json_exchange(
                method="GET",
                path="/internal/v1/cli-config",
                policy=policy,
            )
            if not is_http_2xx_success(status_code=current_res.status_code):
                return f"Orchestration 동기화: HTTP {current_res.status_code}", False
            if _orchestration_cli_config_matches(payload=payload, current=current_res.payload):
                matched = _format_orchestration_readback_note(
                    status_code=current_res.status_code,
                    payload=current_res.payload,
                )
                return matched
        put_res = await orchestration_calling.execute_json_exchange(
            method="PUT",
            path="/internal/v1/cli-config",
            body=payload,
            policy=policy,
        )
        if not is_http_2xx_success(status_code=put_res.status_code):
            return f"Orchestration 동기화: HTTP {put_res.status_code}", False
        get_res = await orchestration_calling.execute_json_exchange(
            method="GET",
            path="/internal/v1/cli-config",
            policy=policy,
        )
    except OrchestrationExcept as error:
        return f"Orchestration 동기화: unreachable ({error.code})", False
    result = _format_orchestration_readback_note(
        status_code=get_res.status_code,
        payload=get_res.payload,
    )
    return result


def _format_orchestration_readback_note(
    *,
    status_code: int,
    payload: JsonValue,
) -> tuple[str, bool]:
    """Format the Orchestration GET /internal/v1/cli-config readback note and clean flag.

    Args:
        status_code: HTTP status from GET /internal/v1/cli-config.
        payload: Decoded JSON response payload.
    Return:
        Tuple ``(status_note, readback_clean)``.
    """
    if not is_http_2xx_success(status_code=status_code):
        return f"Orchestration 동기화: PUT ok, GET HTTP {status_code}", False
    obj = as_json_object(value=payload)
    if obj is not None and obj.get("jsonStream") is True:
        claude_binary = obj.get("claudeBinary")
        claude_suffix = f", claude={claude_binary}" if claude_binary is not None else ""
        ok_note = (
            "Orchestration 동기화 완료: /internal/v1/cli-config "
            f"(codex={obj.get('codexBinary')}, "
            f"agy={obj.get('agyBinary')}{claude_suffix}, jsonStream=true)"
        )
        return ok_note, True
    return "Orchestration 동기화: readback mismatch", False


async def read_and_sync_cli_settings(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    runner_calling: RunnerCalling,
    cache_store: RedisCacheStore | None = None,
    force_sync: bool = False,
) -> CliSettingsResponse:
    """Load DB overrides, probe Runner CLI status, and sync Orchestration with single-flight cache.

    Args:
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        runner_calling: Shared heterarchy-runner caller.
        cache_store: Optional shared Redis cache store for single-flight coalescing.
        force_sync: When True, push config mutations to Runner and Orchestration unconditionally.
    Return:
        CliSettingsResponse with Runner and Orchestration sync notes.
    """
    configured = await load_cli_paths(session=session)
    enabled_map = await load_cli_enabled_map(session=session)
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    mcp_servers = await load_runner_sync_mcp_servers(
        session=session,
        excluded_build_root=excluded_build_root,
    )
    await session.rollback()
    push_config = (
        force_sync or bool(mcp_servers) or bool(configured) or (excluded_build_root is not None)
    )

    async def _compute_settings() -> tuple[CliSettingsResponse, bool]:
        detected, runner_clean = await _fetch_runner_cli_settings(
            configured=configured,
            enabled_map=enabled_map,
            excluded_build_root=excluded_build_root,
            runner_calling=runner_calling,
            push_config=push_config,
            mcp_servers=mcp_servers,
        )
        synced, orch_clean = await _sync_orchestration_cli_config_checked(
            snapshot=detected,
            enabled_map=enabled_map,
            orchestration_calling=orchestration_calling,
            excluded_build_root=excluded_build_root,
            force_put=force_sync,
        )
        return synced, (runner_clean and orch_clean)

    return await fetch_cached_cli_model(
        cache_store=cache_store,
        prefix=CliCacheKeyEnum.SETTINGS_PREFIX,
        configured=configured,
        excluded_build_root=excluded_build_root,
        model_type=CliSettingsResponse,
        ttl_seconds=int(CliCacheBudgetEnum.SETTINGS_TTL_SECONDS),
        lock_ttl_ms=int(CliCacheBudgetEnum.SETTINGS_LOCK_TTL_MS),
        wait_budget_ms=int(CliCacheBudgetEnum.SETTINGS_WAIT_BUDGET_MS),
        compute=_compute_settings,
        enabled_map=enabled_map,
    )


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
    cache_store: RedisCacheStore | None,
) -> CliQuotasResponse:
    """Load configured CLI paths, release read txn, and read quotas via Redis single-flight cache.

    Args:
        session: Open async console database session.
        runner_calling: Pooled heterarchy-runner caller.
        cache_store: Optional shared Redis cache store.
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
        model_type=CliQuotasResponse,
        ttl_seconds=int(CliCacheBudgetEnum.QUOTAS_TTL_SECONDS),
        lock_ttl_ms=int(CliCacheBudgetEnum.QUOTAS_LOCK_TTL_MS),
        wait_budget_ms=int(CliCacheBudgetEnum.QUOTAS_WAIT_BUDGET_MS),
        compute=_compute_quotas,
    )


class ConsoleCliApplication:
    """Coordinate CLI executable settings, DB overrides, quotas, and Orchestration sync."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling,
        orchestration_calling: OrchestrationCalling | None = None,
        cache_store: RedisCacheStore | None = None,
    ) -> None:
        """Bind request-scoped DB session, upstream callers, and optional Redis cache store.

        Args:
            session: Open async console database session.
            runner_calling: Pooled heterarchy-runner caller.
            orchestration_calling: Optional Orchestration caller used by settings/path sync.
            cache_store: Optional shared Redis cache store for single-flight coalescing.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling
        self._orchestration_calling = orchestration_calling
        self._cache_store = cache_store

    async def read_settings(self, *, force_sync: bool = False) -> CliSettingsResponse:
        """Detect CLI tools via Runner and reconcile Orchestration CLI config.

        Args:
            force_sync: When True, push config overrides unconditionally (mutation path).
        Return:
            CliSettingsResponse with effective paths and sync status notes.
        """
        if self._orchestration_calling is None:
            raise RuntimeError("orchestration_calling is required for CLI settings synchronization")
        result = await read_and_sync_cli_settings(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            runner_calling=self._runner_calling,
            cache_store=self._cache_store,
            force_sync=force_sync,
        )
        return result

    async def update_path(self, *, payload: UpdateCliPathRequest) -> CliSettingsResponse:
        """Validate, persist, invalidate CLI caches, and resync Runner and Orchestration.

        Args:
            payload: Requested CLI tool and absolute binary path (or null/empty to clear).
        Return:
            Updated CliSettingsResponse snapshot.
        Raises:
            HTTPException: 422 when path validation fails.
        """
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        try:
            normalized = validate_cli_path_update(
                request=payload,
                extra_forbidden_root=excluded_build_root,
            )
        except ValueError as error:
            raise console_invalid_error(message=str(error)) from error
        await save_cli_path(session=self._session, tool=payload.tool, path=normalized)
        await bump_cli_cache_generation(cache_store=self._cache_store)
        result = await self.read_settings(force_sync=True)
        return result

    async def update_enabled(self, *, payload: UpdateCliEnabledRequest) -> CliSettingsResponse:
        """Validate, persist, invalidate CLI caches, and sync Orchestration CLI enabled flags.

        Args:
            payload: Requested CLI tool key and desired enabled boolean.
        Return:
            Updated CliSettingsResponse snapshot with current enabled flags.
        Raises:
            HTTPException: 400 when tool is unknown or disabling it leaves zero enabled tools.
        """
        current_enabled = await load_cli_enabled_map(session=self._session)
        normalized_tool = _validate_cli_enabled_update(
            request=payload,
            current_enabled=current_enabled,
        )
        await save_cli_enabled(
            session=self._session,
            tool=normalized_tool,
            enabled=payload.enabled,
        )
        await bump_cli_cache_generation(cache_store=self._cache_store)
        result = await self.read_settings(force_sync=True)
        return result

    async def read_quotas(self) -> CliQuotasResponse:
        """Fetch Codex, Antigravity, and Claude Code subscription quotas via heterarchy-runner.

        Args:
            None.
        Return:
            CliQuotasResponse from cache or Runner, or graceful UNAVAILABLE response on failure.
        """
        result = await _read_cached_cli_quotas(
            session=self._session,
            runner_calling=self._runner_calling,
            cache_store=self._cache_store,
        )
        return result
