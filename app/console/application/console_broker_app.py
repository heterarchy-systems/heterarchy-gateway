"""Heterarchy Broker connection settings: PostgreSQL ORM persistence, probes, and sync."""

import asyncio
import hashlib
from dataclasses import replace

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.console_broker_dto import StoredBrokerSettings
from app.console.database.console_hub_orm import BrokerSettingsORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
)
from app.console.schema.broker.console_broker_schema import (
    BrokerSettingsResponse,
    UpdateBrokerSettingsRequest,
)
from app.console.utils.broker_utils import (
    active_broker_nodes,
    build_broker_node,
    build_orchestration_broker_payload,
    default_broker_settings,
    derive_topology_quorum,
    format_last_probe_detail,
    format_tcp_probe_detail,
    probe_broker_node,
    row_to_broker_settings,
    split_host_port,
    summarize_broker_readback,
    with_broker_probed_at,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    BROKER_MODES,
    BrokerTopologyModeEnum,
    ConsoleBrokerBudgetEnum,
    ConsoleCacheKeyPrefixEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import encode_json, validate_json_object
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)
from app.shared.types.upstream_payload import model_to_json_value

_SYNC_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes,
    max_request_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_request_bytes,
    timeout_seconds=ConsoleBrokerBudgetEnum.SYNC_TIMEOUT_MS / 1000.0,
    unbounded_read_timeout=False,
)


async def save_broker_settings(*, session: AsyncSession, settings: StoredBrokerSettings) -> None:
    """Persist Broker settings into the singleton ORM row.

    Args:
        session: Open async console database session.
        settings: Settings to persist.
    Return:
        None.
    """
    nodes_json = encode_json(
        value=[model_to_json_value(model=node) for node in settings.cluster_nodes]
    ).decode("utf-8")
    await session.merge(
        BrokerSettingsORM(
            settings_id=1,
            mode=settings.mode,
            broker_address=settings.broker_address,
            operations_address=settings.operations_address,
            cluster_nodes_json=nodes_json,
            tls_enabled=settings.tls_enabled,
            quorum_size=settings.quorum_size,
            fencing_epoch=settings.fencing_epoch,
            probed_at_ms=settings.probed_at_ms,
            updated_at_ms=settings.updated_at_ms,
        )
    )
    await session.commit()


async def load_broker_settings(*, session: AsyncSession) -> StoredBrokerSettings:
    """Load persisted Broker settings, seeding defaults on first use.

    Args:
        session: Open async console database session.
    Return:
        StoredBrokerSettings.
    """
    row = await session.get(BrokerSettingsORM, 1)
    if row is not None:
        return row_to_broker_settings(row=row)
    settings = default_broker_settings()
    await save_broker_settings(session=session, settings=settings)
    return settings


async def validate_broker_update(
    *,
    session: AsyncSession,
    request: UpdateBrokerSettingsRequest,
) -> StoredBrokerSettings:
    """Validate an update request and convert it into stored settings.

    Args:
        session: Open async console database session.
        request: Update request.
    Return:
        StoredBrokerSettings ready to persist.
    Raises:
        ValueError: The mode, addresses or quorum are invalid.
    """
    if request.mode not in BROKER_MODES:
        raise ValueError("mode must be 'single_node' or 'cluster'")
    split_host_port(address=request.broker_address)
    split_host_port(address=request.operations_address)
    current = await load_broker_settings(session=session)
    nodes = (
        tuple(
            build_broker_node(
                node_id=item.node_id,
                broker_address=item.broker_address.strip(),
                operations_address=item.operations_address.strip(),
            )
            for item in request.cluster_nodes
        )
        or current.cluster_nodes
    )
    for node in nodes:
        split_host_port(address=node.broker_address)
        split_host_port(address=node.operations_address)
    if len({node.node_id for node in nodes}) != len(nodes):
        raise ValueError("cluster node_id values must be unique")
    derived_quorum = derive_topology_quorum(mode=request.mode, node_count=len(nodes))
    if request.mode == BrokerTopologyModeEnum.CLUSTER.value and request.quorum_size is not None:
        if request.quorum_size > len(nodes):
            raise ValueError("quorum_size must not exceed the number of cluster nodes")
        resolved_quorum = request.quorum_size
    else:
        resolved_quorum = derived_quorum
    resolved_epoch = (
        request.fencing_epoch if request.fencing_epoch is not None else current.fencing_epoch
    )
    return StoredBrokerSettings(
        mode=request.mode,
        broker_address=request.broker_address.strip(),
        operations_address=request.operations_address.strip(),
        cluster_nodes=tuple(sorted(nodes, key=lambda node: node.node_id)),
        tls_enabled=request.tls_enabled,
        quorum_size=resolved_quorum,
        fencing_epoch=resolved_epoch,
        probed_at_ms=current.probed_at_ms,
        updated_at_ms=now_epoch_ms(),
    )


async def readback_orchestration_broker_config(
    settings: StoredBrokerSettings,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Attempt a readback from Orchestration's GET /internal/v1/broker-config endpoint.

    Args:
        settings: Locally persisted Broker settings to compare against upstream.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
    Return:
        Readback diagnostic status string; never raises for an absent or failing Orchestration.
    """
    if not orchestration_calling.authorization_present():
        return "skipped: operator token not configured"
    try:
        exchange = await orchestration_calling.execute_json_exchange(
            method="GET",
            path="/internal/v1/broker-config",
            policy=_SYNC_EXCHANGE_POLICY,
        )
    except OrchestrationExcept as error:
        if error.code == "orchestration_invalid_payload":
            return "failed: invalid JSON payload"
        return f"unreachable ({error.code})"
    if not is_http_2xx_success(status_code=exchange.status_code):
        return f"failed: HTTP {exchange.status_code}"
    return summarize_broker_readback(settings=settings, payload=exchange.payload)


async def forward_broker_settings(
    settings: StoredBrokerSettings,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Best-effort forward of the topology to Orchestration's broker-config endpoint.

    Args:
        settings: Broker settings that were just persisted.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
    Return:
        Sync status text; never raises for an absent or failing Orchestration.
    """
    if not orchestration_calling.authorization_present():
        return "skipped: operator token not configured"
    if settings.mode == BrokerTopologyModeEnum.CLUSTER.value and len(settings.cluster_nodes) != int(
        ConsoleBrokerBudgetEnum.REQUIRED_CLUSTER_NODES
    ):
        return "skipped: orchestration requires exactly 3 cluster nodes"
    try:
        exchange = await orchestration_calling.execute_json_exchange(
            method="PUT",
            path="/internal/v1/broker-config",
            body=validate_json_object(value=build_orchestration_broker_payload(settings=settings)),
            policy=_SYNC_EXCHANGE_POLICY,
        )
    except OrchestrationExcept as error:
        return f"failed: orchestration unreachable ({error.code})"
    if is_http_2xx_success(status_code=exchange.status_code):
        return "synced"
    return f"failed: orchestration returned HTTP {exchange.status_code}"


async def probe_broker_settings(
    settings: StoredBrokerSettings,
    sync_status: str,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
) -> BrokerSettingsResponse:
    """Probe every active node, attempt upstream readback and build the settings response.

    Args:
        settings: Broker settings to probe.
        sync_status: Orchestration sync result to report.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
    Return:
        BrokerSettingsResponse with live node status, overall health and probe diagnostics.
    """
    nodes_to_probe = active_broker_nodes(settings=settings)
    async with asyncio.TaskGroup() as group:
        probe_tasks = [
            group.create_task(
                probe_broker_node(
                    node=node,
                    broker_probe_loopback_host=broker_probe_loopback_host,
                )
            )
            for node in nodes_to_probe
        ]
    probed = [task.result() for task in probe_tasks]
    healthy_count = sum(1 for node in probed if node.health_ok)
    healthy = (
        healthy_count >= settings.quorum_size
        if settings.mode == BrokerTopologyModeEnum.CLUSTER.value
        else bool(probed) and probed[0].health_ok
    )
    readback_status = (
        f"skipped ({sync_status})"
        if sync_status.startswith("failed: orchestration unreachable")
        else await readback_orchestration_broker_config(
            settings=settings,
            orchestration_calling=orchestration_calling,
        )
    )
    tcp_detail = format_tcp_probe_detail(settings=settings, probed=probed, healthy=healthy)
    last_probe_detail = format_last_probe_detail(
        tcp_detail=tcp_detail,
        sync_status=sync_status,
        readback_status=readback_status,
    )
    return BrokerSettingsResponse(
        mode=settings.mode,
        broker_address=settings.broker_address,
        operations_address=settings.operations_address,
        tls_enabled=settings.tls_enabled,
        quorum_size=settings.quorum_size,
        fencing_epoch=settings.fencing_epoch,
        healthy=healthy,
        probed_at_ms=now_epoch_ms(),
        nodes=probed,
        updated_at_ms=settings.updated_at_ms,
        orchestration_sync_status=sync_status,
        last_probe_detail=last_probe_detail,
    )


def _broker_read_cache_key(
    *,
    settings: StoredBrokerSettings,
    broker_probe_loopback_host: str | None,
    has_orchestration_auth: bool,
) -> str:
    """Compute a deterministic Redis cache key for a persisted Broker topology read probe.

    Args:
        settings: Persisted Broker topology configuration.
        broker_probe_loopback_host: Optional loopback host alias for TCP probes.
        has_orchestration_auth: Whether Orchestration operator auth is present for readback.
    Return:
        Logical Redis cache key scoped by persisted Broker configuration and probe target.
    """
    nodes_key: list[JsonValue] = [
        [n.node_id, n.broker_address, n.operations_address] for n in settings.cluster_nodes
    ]
    payload: list[JsonValue] = [
        settings.mode,
        settings.broker_address,
        settings.operations_address,
        nodes_key,
        settings.tls_enabled,
        settings.quorum_size,
        settings.fencing_epoch,
        settings.updated_at_ms,
        broker_probe_loopback_host,
        has_orchestration_auth,
    ]
    digest = hashlib.sha256(encode_json(value=payload)).hexdigest()
    return f"{ConsoleCacheKeyPrefixEnum.BROKER_READ}{digest}"


async def _probe_save_and_invalidate(
    *,
    session: AsyncSession,
    settings: StoredBrokerSettings,
    evict_snapshots: tuple[StoredBrokerSettings, ...],
    sync_status: str,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None,
    cache_store: RedisCacheStore | None,
) -> BrokerSettingsResponse:
    """Run a live Broker probe, persist its probe timestamp, and invalidate cached reads.

    Args:
        session: Open async console database session.
        settings: Active Broker settings to probe and record ``probed_at_ms`` onto.
        evict_snapshots: Persisted settings snapshots whose cached read keys must be evicted.
        sync_status: Orchestration sync status reported in the probe response.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Optional loopback host alias for TCP probes.
        cache_store: Optional shared RedisCacheStore to evict.
    Return:
        Freshly probed BrokerSettingsResponse.
    """
    probed = await probe_broker_settings(
        settings=settings,
        sync_status=sync_status,
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    await save_broker_settings(
        session=session,
        settings=with_broker_probed_at(settings=settings, probed_at_ms=probed.probed_at_ms),
    )
    if cache_store is not None and cache_store.pool.config.enabled:
        keys = tuple(
            dict.fromkeys(
                _broker_read_cache_key(
                    settings=snap,
                    broker_probe_loopback_host=broker_probe_loopback_host,
                    has_orchestration_auth=auth,
                )
                for snap in evict_snapshots
                for auth in (False, True)
            )
        )
        if keys:
            await cache_store.delete_keys(keys=keys)
    return probed


async def _read_broker_settings_cached(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None,
    cache_store: RedisCacheStore | None,
) -> BrokerSettingsResponse:
    """Load Broker settings and coalesce live probes via Redis single-flight caching.

    Args:
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Optional loopback host alias for TCP probes.
        cache_store: Optional shared RedisCacheStore.
    Return:
        Cached or freshly probed BrokerSettingsResponse.
    """
    settings = await load_broker_settings(session=session)

    async def _probe_live() -> BrokerSettingsResponse:
        return await probe_broker_settings(
            settings=settings,
            sync_status="not requested",
            orchestration_calling=orchestration_calling,
            broker_probe_loopback_host=broker_probe_loopback_host,
        )

    if cache_store is None or not cache_store.pool.config.enabled:
        return await _probe_live()
    cache_key = _broker_read_cache_key(
        settings=settings,
        broker_probe_loopback_host=broker_probe_loopback_host,
        has_orchestration_auth=orchestration_calling.authorization_present(),
    )

    async def _compute_json() -> str:
        return (await _probe_live()).model_dump_json()

    cached_json = await cache_store.fetch_or_compute_singleflight(
        key=cache_key,
        ttl_seconds=int(ConsoleBrokerBudgetEnum.PROBE_CACHE_TTL_SECONDS),
        compute=_compute_json,
    )
    try:
        return BrokerSettingsResponse.model_validate_json(cached_json)
    except ValidationError:
        await cache_store.delete_keys(keys=(cache_key,))
        return await _probe_live()


async def _request_broker_owner_recovery(
    *,
    orchestration_calling: OrchestrationCalling,
) -> int | None:
    """Invoke Orchestration's owner-recovery endpoint and parse optional ``ownerEpoch``.

    Args:
        orchestration_calling: Shared Orchestration caller carrying operator authorization.
    Return:
        Non-negative recovered fencing epoch when present upstream, else None.
    """
    if not orchestration_calling.authorization_present():
        raise console_conflict_error(message="Orchestration operator token is not configured")
    try:
        exchange = await orchestration_calling.execute_json_exchange(
            method="POST",
            path="/internal/v1/broker-config/recover-owner",
            body=None,
            policy=_SYNC_EXCHANGE_POLICY,
        )
    except OrchestrationExcept as error:
        raise console_conflict_error(
            message=f"Orchestration unreachable during owner recovery ({error.code})"
        ) from error
    parsed_obj = as_json_object(value=exchange.payload)
    if not is_http_2xx_success(status_code=exchange.status_code):
        upstream_msg = (
            None if parsed_obj is None else optional_non_empty_str(value=parsed_obj.get("message"))
        )
        detail = (
            upstream_msg
            if upstream_msg is not None
            else f"Orchestration owner recovery failed (HTTP {exchange.status_code})"
        )
        raise console_conflict_error(message=detail)
    epoch_val = (
        None if parsed_obj is None else optional_strict_int(value=parsed_obj.get("ownerEpoch"))
    )
    return epoch_val if epoch_val is not None and epoch_val >= 0 else None


class ConsoleBrokerApplication:
    """Coordinate Broker topology persistence, live TCP probes, and Orchestration sync."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        orchestration_calling: OrchestrationCalling,
        broker_probe_loopback_host: str | None = None,
        cache_store: RedisCacheStore | None = None,
    ) -> None:
        """Bind the request-scoped database session, Orchestration caller, and cache store.

        Args:
            session: Open async console database session.
            orchestration_calling: Shared Orchestration caller carrying pool and authorization.
            broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
            cache_store: Optional shared RedisCacheStore for Broker probe caching.
        Return:
            None.
        """
        self._session = session
        self._orchestration_calling = orchestration_calling
        self._broker_probe_loopback_host = broker_probe_loopback_host
        self._cache_store = cache_store

    async def read_settings(self) -> BrokerSettingsResponse:
        """Load persisted Broker settings and probe active topology nodes with 10s caching.

        Args:
            None.
        Return:
            BrokerSettingsResponse with live or coalesced probe and readback diagnostics.
        """
        result = await _read_broker_settings_cached(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
            cache_store=self._cache_store,
        )
        return result

    async def update_settings(
        self,
        *,
        payload: UpdateBrokerSettingsRequest,
    ) -> BrokerSettingsResponse:
        """Validate, persist, forward, and probe a Broker topology update.

        Args:
            payload: Validated Broker settings update request.
        Return:
            BrokerSettingsResponse with live probe and sync diagnostics.
        """
        try:
            settings = await validate_broker_update(session=self._session, request=payload)
        except ValueError as error:
            raise console_invalid_error(message=str(error)) from error
        previous = await load_broker_settings(session=self._session)
        await save_broker_settings(session=self._session, settings=settings)
        sync_status = await forward_broker_settings(
            settings=settings,
            orchestration_calling=self._orchestration_calling,
        )
        result = await _probe_save_and_invalidate(
            session=self._session,
            settings=settings,
            evict_snapshots=(previous, settings),
            sync_status=sync_status,
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
            cache_store=self._cache_store,
        )
        return result

    async def probe_settings(self) -> BrokerSettingsResponse:
        """Probe the current persisted Broker topology and record the probe timestamp.

        Args:
            None.
        Return:
            BrokerSettingsResponse with live probe diagnostics.
        """
        settings = await load_broker_settings(session=self._session)
        result = await _probe_save_and_invalidate(
            session=self._session,
            settings=settings,
            evict_snapshots=(settings,),
            sync_status="not requested",
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
            cache_store=self._cache_store,
        )
        return result

    async def recover_owner(self) -> BrokerSettingsResponse:
        """Resynchronize Orchestration Broker owner authority and refresh topology probe.

        Args:
            None.
        Return:
            BrokerSettingsResponse with updated fencing epoch and recovery status.
        """
        upstream_epoch = await _request_broker_owner_recovery(
            orchestration_calling=self._orchestration_calling,
        )
        current = await load_broker_settings(session=self._session)
        recovered_epoch = upstream_epoch if upstream_epoch is not None else current.fencing_epoch
        updated_settings = replace(
            current,
            fencing_epoch=recovered_epoch,
            updated_at_ms=now_epoch_ms(),
        )
        result = await _probe_save_and_invalidate(
            session=self._session,
            settings=updated_settings,
            evict_snapshots=(current, updated_settings),
            sync_status=f"owner-recovered (epoch=#{recovered_epoch})",
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
            cache_store=self._cache_store,
        )
        return result
