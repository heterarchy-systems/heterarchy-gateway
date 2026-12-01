"""Application logic and ORM persistence for Console runtime domain and build-root settings."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    OrchestrationExcludedBuildRootWireDict,
    RunnerCliConfigWireDict,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import HubMetaORM
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.runtime.console_runtime_schema import (
    ConsoleRuntimeSettingsResponse,
    UpdateConsoleRuntimeSettingsRequest,
)
from app.console.utils import cli_utils
from app.console.utils.runtime_settings_utils import (
    effective_forbidden_build_roots,
    load_env_public_origin,
    normalize_excluded_build_root,
    normalize_public_domain,
    sync_cached_excluded_build_root,
    sync_cached_public_domain,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleCliBudgetEnum,
    ConsoleRuntimeMetaKeyEnum,
)
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)


async def load_stored_public_domain(*, session: AsyncSession) -> str | None:
    """Load the user-registered HTTPS public domain from hub_meta and sync the memory cache.

    Args:
        session: Open async console database session.
    Return:
        Normalized HTTPS origin stored in hub_meta, or None when unset/invalid.
    """
    row = await session.get(HubMetaORM, ConsoleRuntimeMetaKeyEnum.PUBLIC_DOMAIN.value)
    if row is None:
        sync_cached_public_domain(value=None)
        return None
    try:
        normalized = normalize_public_domain(raw=row.value)
    except ValueError:
        normalized = None
    sync_cached_public_domain(value=normalized)
    return normalized


async def load_configured_public_domain(*, session: AsyncSession) -> str | None:
    """Resolve the active public HTTPS domain from hub_meta with GATEWAY_PUBLIC_ORIGIN fallback.

    Args:
        session: Open async console database session.
    Return:
        Normalized HTTPS origin from hub_meta or GATEWAY_PUBLIC_ORIGIN, else None.
    """
    stored = await load_stored_public_domain(session=session)
    if stored is not None:
        return stored
    result = load_env_public_origin()
    return result


async def load_stored_excluded_build_root(*, session: AsyncSession) -> str | None:
    """Load the user-registered excluded build root path from hub_meta and sync memory cache.

    Args:
        session: Open async console database session.
    Return:
        Normalized absolute POSIX directory path stored in hub_meta, or None when unset/invalid.
    """
    row = await session.get(HubMetaORM, ConsoleRuntimeMetaKeyEnum.EXCLUDED_BUILD_ROOT.value)
    if row is None:
        sync_cached_excluded_build_root(value=None)
        return None
    try:
        normalized = normalize_excluded_build_root(raw=row.value)
    except ValueError:
        normalized = None
    sync_cached_excluded_build_root(value=normalized)
    return normalized


async def hydrate_runtime_settings_from_database(*, database: ConsoleDatabase) -> None:
    """Best-effort hydrate cached runtime settings from hub_meta during lifespan startup.

    Args:
        database: Application-scoped ConsoleDatabase owner.
    Return:
        None.
    """
    try:
        await database.ensure_schema()
        session = database.create_session()
        try:
            await load_stored_public_domain(session=session)
            await load_stored_excluded_build_root(session=session)
        finally:
            await session.close()
    except Exception:
        return


async def _load_runtime_updated_at_ms(*, session: AsyncSession) -> int:
    """Read the last runtime settings update epoch milliseconds from hub_meta.

    Args:
        session: Open async console database session.
    Return:
        Non-negative Unix timestamp in milliseconds (0 when never updated).
    """
    row = await session.get(HubMetaORM, ConsoleRuntimeMetaKeyEnum.UPDATED_AT_MS.value)
    if row is None:
        return 0
    raw_text = row.value.strip()
    if not raw_text.isdigit():
        return 0
    parsed = int(raw_text)
    result = parsed if parsed >= 0 else 0
    return result


async def _upsert_or_delete_meta_key(
    *,
    session: AsyncSession,
    key: str,
    value: str | None,
) -> None:
    """Stage an insert, update, or delete for one HubMetaORM key without committing yet.

    Args:
        session: Open async console database session.
        key: HubMetaORM primary key.
        value: Non-empty string value to persist, or None to delete the row.
    Return:
        None.
    """
    existing = await session.get(HubMetaORM, key)
    if value is None:
        if existing is not None:
            await session.delete(existing)
        return
    if existing is None:
        session.add(HubMetaORM(key=key, value=value))
    else:
        existing.value = value


async def _load_cli_overrides_map(*, session: AsyncSession) -> dict[str, str]:
    """Load persisted CLI binary path overrides from hub_meta for Runner config preservation.

    Args:
        session: Open async console database session.
    Return:
        Mapping from CLI tool name to registered executable path.
    """
    prefix = cli_utils.META_KEY_PREFIX
    stmt = select(HubMetaORM).where(HubMetaORM.key.startswith(prefix))
    rows = await session.scalars(stmt)
    result = {row.key.removeprefix(prefix): row.value for row in rows}
    return result


async def _best_effort_sync_excluded_build_root(
    *,
    session: AsyncSession,
    excluded_build_root: str | None,
    runner_calling: RunnerCalling | None,
    orchestration_calling: OrchestrationCalling | None,
) -> None:
    """Best-effort propagate excluded_build_root updates to Runner and Orchestration daemons.

    Args:
        session: Open async console database session.
        excluded_build_root: Normalized excluded build root path, or None when cleared.
        runner_calling: Optional pooled heterarchy-runner caller.
        orchestration_calling: Optional Orchestration caller.
    Return:
        None.
    """
    if runner_calling is not None:
        cli_overrides = await _load_cli_overrides_map(session=session)
        runner_body = RunnerCliConfigWireDict(
            codex_path=cli_overrides.get(ConsoleCliProviderEnum.CODEX.value),
            agy_path=cli_overrides.get(ConsoleCliProviderEnum.AGY.value),
            excluded_build_root=excluded_build_root,
        )
        try:
            await runner_calling.update_cli_config(body=runner_body)
        except BaseExcept:
            pass

    if orchestration_calling is not None and orchestration_calling.authorization_present():
        orch_body = OrchestrationExcludedBuildRootWireDict(
            excludedBuildRoot=excluded_build_root or "",
        )
        policy = UpstreamExchangePolicy(
            max_response_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes,
            max_request_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_request_bytes,
            timeout_seconds=ConsoleCliBudgetEnum.SYNC_TIMEOUT_MS / 1000.0,
            unbounded_read_timeout=False,
        )
        try:
            await orchestration_calling.execute_json_exchange(
                method="PUT",
                path="/internal/v1/cli-config",
                body=orch_body,
                policy=policy,
            )
        except OrchestrationExcept, BaseExcept:
            pass


def _build_runtime_settings_response(
    *,
    stored_public_domain: str | None,
    stored_excluded_build_root: str | None,
    gateway_origin: str,
    updated_at_ms: int,
) -> ConsoleRuntimeSettingsResponse:
    """Assemble a validated ConsoleRuntimeSettingsResponse from persisted and effective state.

    Args:
        stored_public_domain: Persisted HubMetaORM public_domain or None.
        stored_excluded_build_root: Persisted HubMetaORM excluded_build_root or None.
        gateway_origin: Request-resolved Gateway origin without trailing slash.
        updated_at_ms: Non-negative timestamp of the last update.
    Return:
        ConsoleRuntimeSettingsResponse.
    """
    configured_domain = stored_public_domain or load_env_public_origin()
    effective_mcp_origin = configured_domain if configured_domain is not None else gateway_origin
    effective_roots = [
        str(root) for root in effective_forbidden_build_roots(extra_root=stored_excluded_build_root)
    ]
    result = ConsoleRuntimeSettingsResponse(
        public_domain=stored_public_domain,
        effective_gateway_origin=gateway_origin,
        effective_mcp_origin=effective_mcp_origin,
        mcp_domain_registered=configured_domain is not None,
        excluded_build_root=stored_excluded_build_root,
        effective_excluded_build_roots=effective_roots,
        updated_at_ms=updated_at_ms,
    )
    return result


async def _persist_and_sync_runtime_settings(
    *,
    session: AsyncSession,
    payload: UpdateConsoleRuntimeSettingsRequest,
    gateway_origin: str,
    runner_calling: RunnerCalling | None,
    orchestration_calling: OrchestrationCalling | None,
) -> ConsoleRuntimeSettingsResponse:
    """Validate, persist, cache, and propagate unified Console runtime settings.

    Args:
        session: Open async console database session.
        payload: Incoming runtime settings update request.
        gateway_origin: Request-resolved Gateway origin without trailing slash.
        runner_calling: Optional Runner caller for best-effort CLI config sync.
        orchestration_calling: Optional Orchestration caller for best-effort CLI config sync.
    Return:
        Updated ConsoleRuntimeSettingsResponse.
    Raises:
        HTTPException: 422 when public_domain or excluded_build_root fails validation.
    """
    try:
        normalized_domain = normalize_public_domain(raw=payload.public_domain)
        normalized_build_root = normalize_excluded_build_root(raw=payload.excluded_build_root)
    except ValueError as error:
        raise console_invalid_error(message=str(error)) from error

    previous_updated_at = await _load_runtime_updated_at_ms(session=session)
    updated_at_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[previous_updated_at],
    )
    await _upsert_or_delete_meta_key(
        session=session,
        key=ConsoleRuntimeMetaKeyEnum.PUBLIC_DOMAIN.value,
        value=normalized_domain,
    )
    await _upsert_or_delete_meta_key(
        session=session,
        key=ConsoleRuntimeMetaKeyEnum.EXCLUDED_BUILD_ROOT.value,
        value=normalized_build_root,
    )
    await _upsert_or_delete_meta_key(
        session=session,
        key=ConsoleRuntimeMetaKeyEnum.UPDATED_AT_MS.value,
        value=str(updated_at_ms),
    )
    await session.commit()

    sync_cached_public_domain(value=normalized_domain)
    sync_cached_excluded_build_root(value=normalized_build_root)
    await _best_effort_sync_excluded_build_root(
        session=session,
        excluded_build_root=normalized_build_root,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
    )
    result = _build_runtime_settings_response(
        stored_public_domain=normalized_domain,
        stored_excluded_build_root=normalized_build_root,
        gateway_origin=gateway_origin,
        updated_at_ms=updated_at_ms,
    )
    return result


class ConsoleRuntimeSettingsApplication:
    """Coordinate unified Console public domain, remote MCP origin, and build-root settings."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling | None = None,
        orchestration_calling: OrchestrationCalling | None = None,
    ) -> None:
        """Bind request-scoped database session and optional upstream daemon callers.

        Args:
            session: Open async console database session.
            runner_calling: Optional pooled heterarchy-runner caller.
            orchestration_calling: Optional Orchestration caller.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling
        self._orchestration_calling = orchestration_calling

    async def read_settings(self, *, gateway_origin: str) -> ConsoleRuntimeSettingsResponse:
        """Read persisted runtime settings and compute effective Gateway/MCP origins.

        Args:
            gateway_origin: Externally visible Gateway origin resolved for this request.
        Return:
            ConsoleRuntimeSettingsResponse.
        """
        stored_domain = await load_stored_public_domain(session=self._session)
        stored_build_root = await load_stored_excluded_build_root(session=self._session)
        updated_at_ms = await _load_runtime_updated_at_ms(session=self._session)
        result = _build_runtime_settings_response(
            stored_public_domain=stored_domain,
            stored_excluded_build_root=stored_build_root,
            gateway_origin=gateway_origin,
            updated_at_ms=updated_at_ms,
        )
        return result

    async def update_settings(
        self,
        *,
        payload: UpdateConsoleRuntimeSettingsRequest,
        gateway_origin: str,
    ) -> ConsoleRuntimeSettingsResponse:
        """Validate, persist, and propagate Console runtime settings updates.

        Args:
            payload: Candidate public_domain and excluded_build_root values.
            gateway_origin: Externally visible Gateway origin resolved for this request.
        Return:
            Updated ConsoleRuntimeSettingsResponse.
        """
        result = await _persist_and_sync_runtime_settings(
            session=self._session,
            payload=payload,
            gateway_origin=gateway_origin,
            runner_calling=self._runner_calling,
            orchestration_calling=self._orchestration_calling,
        )
        return result
