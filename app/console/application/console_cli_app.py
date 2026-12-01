"""CLI connection registry: PostgreSQL ORM persistence, Runner detection/quotas, and Orchestration sync."""

from pathlib import Path

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    OrchestrationCliConfigWireDict,
    RunnerCliConfigWireDict,
)
from app.console.application.runtime.console_runtime_settings_app import (
    load_stored_excluded_build_root,
)
from app.console.database.console_hub_orm import HubMetaORM
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.cli.console_cli_schema import (
    AntigravityQuotas,
    CliQuotasResponse,
    CliSettingsResponse,
    CliToolStatus,
    UpdateCliPathRequest,
)
from app.console.utils import cli_utils
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CliLoginStateEnum,
    CliQuotaStateEnum,
    CliResolutionSourceEnum,
    ConsoleCliBudgetEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)


async def load_cli_paths(*, session: AsyncSession) -> dict[str, str]:
    """Load user-registered CLI paths from hub_meta.

    Args:
        session: Open async console database session.
    Return:
        Mapping from tool key to registered path.
    """
    prefix = cli_utils.META_KEY_PREFIX
    stmt = select(HubMetaORM).where(HubMetaORM.key.startswith(prefix))
    rows = await session.scalars(stmt)
    result = {row.key.removeprefix(prefix): row.value for row in rows}
    return result


async def _clear_cli_path(*, session: AsyncSession, existing: HubMetaORM | None) -> None:
    """Remove an existing CLI override row when clearing registration.

    Args:
        session: Open async console database session.
        existing: Stored HubMetaORM row or None.
    Return:
        None.
    """
    if existing is not None:
        await session.delete(existing)
        await session.commit()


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
        await _clear_cli_path(session=session, existing=existing)
        return
    if existing is None:
        session.add(HubMetaORM(key=key, value=path))
    else:
        existing.value = path
    await session.commit()


def _require_executable_file(*, resolved: Path) -> None:
    """Validate that resolved points to an existing executable file.

    Args:
        resolved: Resolved filesystem Path to inspect.
    Return:
        None when executable.
    Raises:
        ValueError: Path does not exist or is not executable.
    """
    if not resolved.is_file():
        raise ValueError(f"not a file: {resolved}")
    if not cli_utils.is_runnable_file(path=resolved):
        raise ValueError(f"not an executable file: {resolved}")


def _validate_non_empty_cli_path(
    *,
    raw: str,
    extra_forbidden_root: str | None = None,
) -> str:
    """Validate an explicit candidate path without executing the binary.

    Args:
        raw: Non-empty stripped CLI binary path string.
        extra_forbidden_root: Optional DB-persisted excluded build root path.
    Return:
        Normalized expanded candidate path string.
    Raises:
        ValueError: Relative path, forbidden build root path, or unusable binary.
    """
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("CLI path must be absolute")
    if cli_utils.is_under_forbidden_build_root(
        path=candidate,
        extra_root=extra_forbidden_root,
    ):
        raise ValueError("CLI path must not be under an excluded build root")
    resolved = candidate.resolve()
    if cli_utils.is_under_forbidden_build_root(
        path=resolved,
        extra_root=extra_forbidden_root,
    ):
        raise ValueError("CLI path must not be under an excluded build root")
    _require_executable_file(resolved=resolved)
    if not cli_utils.looks_like_native_or_script(path=resolved):
        raise ValueError(f"not a native binary or script: {resolved}")
    result = str(candidate)
    return result


def validate_cli_path_update(
    request: UpdateCliPathRequest,
    *,
    extra_forbidden_root: str | None = None,
) -> str | None:
    """Validate a CLI path registration request.

    Args:
        request: Registration request.
        extra_forbidden_root: Optional DB-persisted excluded build root path.
    Return:
        Normalized absolute path, or None when the registration is cleared.
    Raises:
        ValueError: Unknown tool or an unusable path.
    """
    if request.tool not in cli_utils.CLI_BINARY_NAMES:
        raise ValueError(f"unknown CLI tool: {request.tool}")
    raw = (request.path or "").strip()
    if not raw:
        return None
    result = _validate_non_empty_cli_path(
        raw=raw,
        extra_forbidden_root=extra_forbidden_root,
    )
    return result


def _runner_path_params(*, configured: dict[str, str]) -> dict[str, str] | None:
    """Build optional codex_path/agy_path query parameters for Runner endpoints.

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


def _unavailable_cli_settings(
    *,
    configured: dict[str, str],
    runner_note: str,
) -> CliSettingsResponse:
    """Build a degraded CliSettingsResponse when heterarchy-runner cannot be reached.

    Args:
        configured: User-registered paths stored in Gateway DB.
        runner_note: Human-readable Runner diagnostic note.
    Return:
        Graceful CliSettingsResponse preserving DB-registered paths.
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
) -> str | None:
    """Push DB-stored CLI binary overrides to Runner PUT /v1/cli/config.

    Args:
        configured: Registered CLI path mapping loaded from HubMetaORM.
        excluded_build_root: Persisted excluded build root path from HubMetaORM, if any.
        runner_calling: Shared heterarchy-runner caller.
    Return:
        Optional non-fatal Runner sync note, or None when clean.
    Raises:
        HTTPException: When Runner explicitly rejects an override path with 400.
    """
    put_body = RunnerCliConfigWireDict(
        codex_path=configured.get(ConsoleCliProviderEnum.CODEX.value),
        agy_path=configured.get(ConsoleCliProviderEnum.AGY.value),
        excluded_build_root=excluded_build_root,
    )
    try:
        exchange = await runner_calling.update_cli_config(body=put_body)
    except BaseExcept as error:
        unreachable_note = f"Runner 동기화: unreachable ({error.code})"
        return unreachable_note
    if exchange.status_code == status.HTTP_400_BAD_REQUEST:
        raise console_invalid_error(message=_runner_bad_request_detail(payload=exchange.payload))
    if not is_http_2xx_success(status_code=exchange.status_code):
        status_note = f"Runner 설정 동기화: HTTP {exchange.status_code}"
        return status_note
    return None


async def _fetch_runner_cli_settings(
    *,
    configured: dict[str, str],
    excluded_build_root: str | None,
    runner_calling: RunnerCalling,
) -> CliSettingsResponse:
    """Sync CLI overrides with Runner and fetch live CLI detection snapshot.

    Args:
        configured: Persisted HubMetaORM CLI path overrides.
        excluded_build_root: Persisted excluded build root path from HubMetaORM, if any.
        runner_calling: Shared heterarchy-runner caller.
    Return:
        Validated CliSettingsResponse or graceful degraded snapshot when Runner is down.
    """
    sync_note = await _push_runner_cli_config(
        configured=configured,
        excluded_build_root=excluded_build_root,
        runner_calling=runner_calling,
    )
    try:
        exchange = await runner_calling.read_cli_settings(
            params=_runner_path_params(configured=configured),
        )
    except BaseExcept as error:
        fallback = _unavailable_cli_settings(
            configured=configured,
            runner_note=sync_note or f"Runner 동기화: unreachable ({error.code})",
        )
        return fallback
    if not is_http_2xx_success(status_code=exchange.status_code):
        http_fallback = _unavailable_cli_settings(
            configured=configured,
            runner_note=sync_note or f"Runner 조회: HTTP {exchange.status_code}",
        )
        return http_fallback
    result = _decode_cli_settings(
        payload=exchange.payload, configured=configured, sync_note=sync_note
    )
    return result


def _decode_cli_settings(
    *,
    payload: JsonValue,
    configured: dict[str, str],
    sync_note: str | None,
) -> CliSettingsResponse:
    """Validate Runner CliSettingsResponse payload and append any Runner sync caveat.

    Args:
        payload: Decoded JSON response from GET /v1/cli/settings.
        configured: Registered paths for fallback construction if invalid.
        sync_note: Optional PUT /v1/cli/config warning note.
    Return:
        Validated CliSettingsResponse.
    """
    try:
        snapshot = CliSettingsResponse.model_validate(payload)
    except ValidationError:
        invalid_fallback = _unavailable_cli_settings(
            configured=configured,
            runner_note=sync_note or "Runner 조회: invalid response payload",
        )
        return invalid_fallback
    if sync_note is not None:
        noted = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
        return noted
    return snapshot


async def sync_orchestration_cli_config(
    snapshot: CliSettingsResponse,
    orchestration_calling: OrchestrationCalling,
    *,
    excluded_build_root: str | None = None,
) -> CliSettingsResponse:
    """Forward effective CLI paths and JSON stream mode to Orchestration /internal/v1/cli-config.

    Args:
        snapshot: Detected CLI tools snapshot.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        excluded_build_root: Optional persisted excluded build root path from HubMetaORM.
    Return:
        Updated CliSettingsResponse with live Orchestration sync/readback note appended.
    """
    if not orchestration_calling.authorization_present():
        sync_note = "Orchestration 동기화: skipped (operator token not configured)"
        skipped = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
        return skipped

    by_tool = {item.tool: item for item in snapshot.tools}
    codex_item = by_tool.get(ConsoleCliProviderEnum.CODEX.value)
    agy_item = by_tool.get(ConsoleCliProviderEnum.AGY.value)
    codex_bin = codex_item.effective_path if codex_item is not None else None
    agy_bin = agy_item.effective_path if agy_item is not None else None
    payload = OrchestrationCliConfigWireDict(
        codexBinary=codex_bin or ConsoleCliProviderEnum.CODEX.value,
        agyBinary=agy_bin or ConsoleCliProviderEnum.AGY.value,
        jsonStream=True,
        excludedBuildRoot=excluded_build_root,
    )
    policy = UpstreamExchangePolicy(
        max_response_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes,
        max_request_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_request_bytes,
        timeout_seconds=ConsoleCliBudgetEnum.SYNC_TIMEOUT_MS / 1000.0,
        unbounded_read_timeout=False,
    )
    sync_note = await _exchange_orchestration_cli_config(
        payload=payload,
        policy=policy,
        orchestration_calling=orchestration_calling,
    )
    result = cli_utils.append_cli_sync_note(snapshot=snapshot, sync_note=sync_note)
    return result


async def _exchange_orchestration_cli_config(
    *,
    payload: OrchestrationCliConfigWireDict,
    policy: UpstreamExchangePolicy,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Execute PUT and readback GET against Orchestration /internal/v1/cli-config.

    Args:
        payload: CLI config body to synchronize.
        policy: Bounded HTTP exchange policy.
        orchestration_calling: Shared Orchestration upstream caller.
    Return:
        Human-readable Orchestration sync status note.
    """
    try:
        put_res = await orchestration_calling.execute_json_exchange(
            method="PUT",
            path="/internal/v1/cli-config",
            body=payload,
            policy=policy,
        )
        if not is_http_2xx_success(status_code=put_res.status_code):
            put_note = f"Orchestration 동기화: HTTP {put_res.status_code}"
            return put_note
        get_res = await orchestration_calling.execute_json_exchange(
            method="GET",
            path="/internal/v1/cli-config",
            policy=policy,
        )
    except OrchestrationExcept as error:
        unreachable = f"Orchestration 동기화: unreachable ({error.code})"
        return unreachable
    result = _format_orchestration_readback_note(
        status_code=get_res.status_code,
        payload=get_res.payload,
    )
    return result


def _format_orchestration_readback_note(*, status_code: int, payload: JsonValue) -> str:
    """Format the Orchestration GET /internal/v1/cli-config readback note.

    Args:
        status_code: HTTP status from GET /internal/v1/cli-config.
        payload: Decoded JSON response payload.
    Return:
        Status note string appended to CliSettingsResponse.
    """
    if not is_http_2xx_success(status_code=status_code):
        http_note = f"Orchestration 동기화: PUT ok, GET HTTP {status_code}"
        return http_note
    obj = as_json_object(value=payload)
    if obj is not None and obj.get("jsonStream") is True:
        ok_note = (
            "Orchestration 동기화 완료: /internal/v1/cli-config "
            f"(codex={obj.get('codexBinary')}, "
            f"agy={obj.get('agyBinary')}, jsonStream=true)"
        )
        return ok_note
    mismatch = "Orchestration 동기화: readback mismatch"
    return mismatch


async def read_and_sync_cli_settings(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    runner_calling: RunnerCalling,
) -> CliSettingsResponse:
    """Load DB overrides, probe Runner CLI status, and sync Orchestration configuration.

    Args:
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        runner_calling: Shared heterarchy-runner caller.
    Return:
        CliSettingsResponse with Runner and Orchestration sync notes.
    """
    configured = await load_cli_paths(session=session)
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    detected = await _fetch_runner_cli_settings(
        configured=configured,
        excluded_build_root=excluded_build_root,
        runner_calling=runner_calling,
    )
    result = await sync_orchestration_cli_config(
        snapshot=detected,
        orchestration_calling=orchestration_calling,
        excluded_build_root=excluded_build_root,
    )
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
        ),
        observed_at_ms=now_epoch_ms(),
    )
    return result


class ConsoleCliApplication:
    """Coordinate CLI executable settings, DB overrides, quotas, and Orchestration sync."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling,
        orchestration_calling: OrchestrationCalling | None = None,
    ) -> None:
        """Bind request-scoped DB session and upstream callers.

        Args:
            session: Open async console database session.
            runner_calling: Pooled heterarchy-runner caller.
            orchestration_calling: Optional Orchestration caller used by settings/path sync.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling
        self._orchestration_calling = orchestration_calling

    async def read_settings(self) -> CliSettingsResponse:
        """Detect CLI tools via Runner and synchronize Orchestration CLI config.

        Args:
            None.
        Return:
            CliSettingsResponse with effective paths and sync status notes.
        """
        if self._orchestration_calling is None:
            raise RuntimeError("orchestration_calling is required for CLI settings synchronization")
        result = await read_and_sync_cli_settings(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            runner_calling=self._runner_calling,
        )
        return result

    async def update_path(self, *, payload: UpdateCliPathRequest) -> CliSettingsResponse:
        """Validate, persist, sync to Runner, and sync Orchestration CLI configuration.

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
        result = await self.read_settings()
        return result

    async def read_quotas(self) -> CliQuotasResponse:
        """Fetch Codex and Antigravity subscription quota windows via heterarchy-runner.

        Args:
            None.
        Return:
            CliQuotasResponse from Runner, or graceful UNAVAILABLE response on upstream failure.
        """
        configured = await load_cli_paths(session=self._session)
        try:
            exchange = await self._runner_calling.read_cli_quotas(
                params=_runner_path_params(configured=configured),
            )
        except BaseExcept:
            unavailable = _unavailable_cli_quotas()
            return unavailable
        if not is_http_2xx_success(status_code=exchange.status_code):
            http_unavailable = _unavailable_cli_quotas()
            return http_unavailable
        try:
            result = CliQuotasResponse.model_validate(exchange.payload)
        except ValidationError:
            invalid_unavailable = _unavailable_cli_quotas()
            return invalid_unavailable
        return result
