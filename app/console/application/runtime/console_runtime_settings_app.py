"""Application logic and ORM persistence for Console runtime domain and build-root settings."""

import hashlib
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Sequence

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    OrchestrationCliEnabledWireDict,
    OrchestrationExcludedBuildRootWireDict,
    RunnerCliConfigWireDict,
    RunnerMcpServerWireDict,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    load_runner_sync_mcp_servers,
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
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_cli_enums import (
    CliCacheBudgetEnum,
    CliCacheKeyEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleCliBudgetEnum,
    ConsoleRuntimeMetaKeyEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import validate_json_object
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)


async def read_cli_cache_generation(*, cache_store: RedisCacheStore | None) -> str:
    """Read the active CLI cache invalidation generation token from Redis.

    Args:
        cache_store: Optional shared Redis cache store.
    Return:
        Stored generation token string, or ``"0"`` when unset, disabled, or unavailable.
    """
    if cache_store is None or not cache_store.pool.config.enabled:
        return "0"
    stored = await cache_store.read_str(
        key=CliCacheKeyEnum.CACHE_GENERATION_KEY.value,
        fail_open=True,
    )
    result = stored if stored else "0"
    return result


async def bump_cli_cache_generation(*, cache_store: RedisCacheStore) -> None:
    """Advance the Redis CLI cache generation token to invalidate all CLI cache permutations.

    Args:
        cache_store: Shared Redis cache store.
    Return:
        None.
    """
    if not cache_store.pool.config.enabled:
        return
    token = f"{now_epoch_ms()}-{secrets.token_hex(int(CliCacheBudgetEnum.GENERATION_TOKEN_BYTES))}"
    await cache_store.write_str(
        key=CliCacheKeyEnum.CACHE_GENERATION_KEY.value,
        value=token,
        ttl_seconds=int(CliCacheBudgetEnum.GENERATION_TTL_SECONDS),
        fail_open=True,
    )


def build_cli_cache_key(
    *,
    prefix: CliCacheKeyEnum,
    generation: str,
    configured: dict[str, str],
    excluded_build_root: str | None,
    enabled_map: dict[str, bool] | None,
) -> str:
    """Build a deterministic Redis cache key from CLI binary overrides and build-root scope.

    Args:
        prefix: Logical CLI cache key prefix (quotas or settings).
        generation: Current CLI cache generation token.
        configured: Registered CLI path overrides loaded from HubMetaORM.
        excluded_build_root: Optional persisted excluded build root path.
        enabled_map: Optional persisted per-CLI enabled flags keyed by tool name.
    Return:
        Canonical logical Redis cache key string.
    """
    key_payload: dict[str, JsonValue] = {
        "paths": [[tool, path] for tool, path in sorted(configured.items()) if path],
        "excluded_build_root": excluded_build_root,
    }
    if enabled_map is not None:
        key_payload["enabled"] = [[tool, enabled] for tool, enabled in sorted(enabled_map.items())]
    canonical = json.dumps(key_payload, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    result = f"{prefix.value}{generation}:{digest}"
    return result


async def fetch_cached_cli_model[TModel: StrictSchemaModel](
    *,
    cache_store: RedisCacheStore,
    prefix: CliCacheKeyEnum,
    configured: dict[str, str],
    excluded_build_root: str | None,
    enabled_map: dict[str, bool] | None,
    model_type: type[TModel],
    ttl_seconds: int,
    lock_ttl_ms: int,
    wait_budget_ms: int,
    compute: Callable[[], Awaitable[tuple[TModel, bool]]],
) -> TModel:
    """Fetch a typed CLI response from Redis or coalesce concurrent recomputation via single-flight.

    Args:
        cache_store: Shared Redis cache store.
        prefix: Logical CLI cache key prefix (quotas or settings).
        configured: Registered CLI path overrides loaded from HubMetaORM.
        excluded_build_root: Optional persisted excluded build root path.
        model_type: Concrete StrictSchemaModel class used to decode cached JSON.
        ttl_seconds: Positive Redis cache TTL in seconds.
        lock_ttl_ms: Positive single-flight lock TTL in milliseconds.
        wait_budget_ms: Non-negative follower wait budget in milliseconds.
        compute: Async producer returning ``(model, allow_cache)``.
        enabled_map: Optional persisted per-CLI enabled flags included in the cache key.
    Return:
        Cached, coalesced, or freshly computed ``TModel`` instance.
    """
    if not cache_store.pool.config.enabled:
        fresh, _allow_cache = await compute()
        return fresh

    generation = await read_cli_cache_generation(cache_store=cache_store)
    cache_key = build_cli_cache_key(
        prefix=prefix,
        generation=generation,
        configured=configured,
        excluded_build_root=excluded_build_root,
        enabled_map=enabled_map,
    )
    allow_cache_flag = False
    computed_model: TModel | None = None

    async def _compute_json() -> str:
        nonlocal allow_cache_flag, computed_model
        allow_cache_flag = False
        computed_model = None
        model, allow_cache = await compute()
        allow_cache_flag = allow_cache
        computed_model = model
        return model.model_dump_json()

    def _should_cache(_serialized: str) -> bool:
        return allow_cache_flag

    raw_json = await cache_store.fetch_or_compute_singleflight(
        key=cache_key,
        ttl_seconds=ttl_seconds,
        compute=_compute_json,
        should_cache=_should_cache,
        lock_ttl_ms=lock_ttl_ms,
        wait_budget_ms=wait_budget_ms,
    )
    if computed_model is not None:
        return computed_model
    try:
        decoded = model_type.model_validate_json(raw_json)
    except ValidationError:
        await cache_store.delete_keys(keys=(cache_key,), fail_open=True)
        fallback, _allow_fallback = await compute()
        return fallback
    return decoded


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


_LOGGER = logging.getLogger(__name__)


async def hydrate_runtime_settings_from_database(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
) -> None:
    """Hydrate cached runtime settings and disabled CLI flags on startup with narrow error handling.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Startup Orchestration caller used to sync disabled CLI flags.
    Return:
        None.
    """
    try:
        await database.ensure_schema()
        session = database.create_session()
        try:
            await load_stored_public_domain(session=session)
            await load_stored_excluded_build_root(session=session)
            enabled_map = await load_cli_enabled_map(session=session)
        finally:
            await session.close()
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        _LOGGER.warning("Skipping startup runtime settings hydration: %s", error)
        return
    if orchestration_calling.authorization_present() and any(
        not enabled for enabled in enabled_map.values()
    ):
        try:
            await _best_effort_sync_cli_enabled_flags(
                enabled_map=enabled_map,
                orchestration_calling=orchestration_calling,
            )
        except (OrchestrationExcept, BaseExcept) as error:
            _LOGGER.warning("Startup CLI enabled-flag sync to Orchestration failed: %s", error)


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


async def load_cli_paths(*, session: AsyncSession) -> dict[str, str]:
    """Load user-registered CLI binary path overrides from hub_meta.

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


async def load_cli_enabled_map(*, session: AsyncSession) -> dict[str, bool]:
    """Load persisted per-CLI enabled flags from hub_meta, defaulting absent tools to True.

    Args:
        session: Open async console database session.
    Return:
        Mapping across codex, agy, and claude indicating whether each CLI tool is enabled.
    """
    prefix = cli_utils.CLI_ENABLED_META_KEY_PREFIX
    stmt = select(HubMetaORM).where(HubMetaORM.key.startswith(prefix))
    rows = await session.scalars(stmt)
    stored = {row.key.removeprefix(prefix): row.value.strip().lower() for row in rows}
    result = {tool: stored.get(tool, "true") != "false" for tool in cli_utils.CLI_BINARY_NAMES}
    return result


async def assert_cli_providers_enabled(
    *,
    session: AsyncSession,
    providers: Sequence[str],
) -> dict[str, bool]:
    """Reject explicit selection of any disabled CLI provider fail-closed with HTTP 422.

    Args:
        session: Open async console database session.
        providers: Candidate CLI provider names requested by the caller.
    Return:
        Loaded per-CLI enabled map when all requested providers are enabled.
    """
    enabled_map = await load_cli_enabled_map(session=session)
    for raw_provider in providers:
        provider = raw_provider.strip().lower()
        if provider in cli_utils.CLI_BINARY_NAMES and not enabled_map.get(provider, True):
            raise BaseExcept(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="CLI_PROVIDER_DISABLED",
                message=f"CLI provider '{provider}' is disabled in Console settings.",
                retryable=False,
            )
    return enabled_map


async def _best_effort_sync_cli_enabled_flags(
    *,
    enabled_map: dict[str, bool],
    orchestration_calling: OrchestrationCalling,
) -> None:
    """Best-effort push persisted CLI enabled booleans to Orchestration PUT /internal/v1/cli-config.

    Args:
        enabled_map: Persisted enabled flags keyed by CLI tool name.
        orchestration_calling: Authorized Orchestration caller.
    Return:
        None.
    """
    body = OrchestrationCliEnabledWireDict(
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
    try:
        await orchestration_calling.execute_json_exchange(
            method="PUT",
            path="/internal/v1/cli-config",
            body=body,
            policy=policy,
        )
    except OrchestrationExcept, BaseExcept:
        return


def build_runner_cli_config_body(
    *,
    configured: dict[str, str],
    excluded_build_root: str | None,
    mcp_servers: Sequence[RunnerMcpServerWireDict],
) -> RunnerCliConfigWireDict:
    """Build the Runner PUT /v1/cli/config wire payload from persisted overrides, root, and MCPs.

    Args:
        configured: Registered CLI path overrides keyed by tool.
        excluded_build_root: Persisted excluded build root path, or None when unset.
        mcp_servers: Runner-eligible pre-registered MCP server definitions.
    Return:
        Closed RunnerCliConfigWireDict ready for Runner synchronization.
    """
    serialized: list[JsonValue] = [validate_json_object(value=item) for item in mcp_servers]
    body = RunnerCliConfigWireDict(
        codex_path=configured.get(ConsoleCliProviderEnum.CODEX.value),
        agy_path=configured.get(ConsoleCliProviderEnum.AGY.value),
        claude_path=configured.get(ConsoleCliProviderEnum.CLAUDE.value),
        excluded_build_root=excluded_build_root,
        mcp_servers=serialized,
    )
    return body


async def _best_effort_sync_excluded_build_root(
    *,
    session: AsyncSession,
    excluded_build_root: str | None,
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling,
) -> None:
    """Best-effort propagate excluded_build_root updates to Runner and Orchestration daemons.

    Args:
        session: Open async console database session.
        excluded_build_root: Normalized excluded build root path, or None when cleared.
        runner_calling: Pooled heterarchy-runner caller.
        orchestration_calling: Orchestration caller.
    Return:
        None.
    """
    cli_overrides = await load_cli_paths(session=session)
    mcp_servers = await load_runner_sync_mcp_servers(
        session=session,
        excluded_build_root=excluded_build_root,
    )
    runner_body = build_runner_cli_config_body(
        configured=cli_overrides,
        excluded_build_root=excluded_build_root,
        mcp_servers=mcp_servers,
    )
    try:
        await runner_calling.update_cli_config(body=validate_json_object(value=runner_body))
    except BaseExcept as error:
        _LOGGER.warning("Runner excluded_build_root sync failed: %s", error)

    if orchestration_calling.authorization_present():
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
        except (OrchestrationExcept, BaseExcept) as error:
            _LOGGER.warning("Orchestration excluded_build_root sync failed: %s", error)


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
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling,
    cache_store: RedisCacheStore,
) -> ConsoleRuntimeSettingsResponse:
    """Validate, persist, cache, and propagate unified Console runtime settings.

    Args:
        session: Open async console database session.
        payload: Incoming runtime settings update request.
        gateway_origin: Request-resolved Gateway origin without trailing slash.
        runner_calling: Runner caller for best-effort CLI config sync.
        orchestration_calling: Orchestration caller for best-effort CLI config sync.
        cache_store: Shared Redis cache store for immediate CLI cache invalidation.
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
    await bump_cli_cache_generation(cache_store=cache_store)
    result = _build_runtime_settings_response(
        stored_public_domain=normalized_domain,
        stored_excluded_build_root=normalized_build_root,
        gateway_origin=gateway_origin,
        updated_at_ms=updated_at_ms,
    )
    return result


class ConsoleRuntimeSettingsReadApplication:
    """Read unified Console public domain, remote MCP origin, and build-root settings."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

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


class ConsoleRuntimeSettingsMutationApplication:
    """Persist and propagate unified Console runtime domain and build-root updates."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling,
        orchestration_calling: OrchestrationCalling,
        cache_store: RedisCacheStore,
    ) -> None:
        """Bind request-scoped database session, upstream daemon callers, and cache store.

        Args:
            session: Open async console database session.
            runner_calling: Pooled heterarchy-runner caller.
            orchestration_calling: Orchestration caller.
            cache_store: Shared Redis cache store for CLI cache invalidation.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling
        self._orchestration_calling = orchestration_calling
        self._cache_store = cache_store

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
            cache_store=self._cache_store,
        )
        return result
