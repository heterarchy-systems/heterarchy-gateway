"""Heterarchy Broker connection settings: PostgreSQL ORM persistence, probes, and sync."""

import asyncio
from dataclasses import replace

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
)
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import encode_json, validate_json_object
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
)
from app.shared.types.upstream_payload import model_to_json_value


def _sync_exchange_policy() -> UpstreamExchangePolicy:
    """Build bounded upstream timeout/size policy for Orchestration broker-config calls.

    Args:
        None.
    Return:
        UpstreamExchangePolicy bounded by ConsoleBrokerBudgetEnum.SYNC_TIMEOUT_MS.
    """
    result = UpstreamExchangePolicy(
        max_response_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes,
        max_request_bytes=DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_request_bytes,
        timeout_seconds=ConsoleBrokerBudgetEnum.SYNC_TIMEOUT_MS / 1000.0,
        unbounded_read_timeout=False,
    )
    return result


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
    existing = await session.get(BrokerSettingsORM, 1)
    if existing is None:
        session.add(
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
    else:
        existing.mode = settings.mode
        existing.broker_address = settings.broker_address
        existing.operations_address = settings.operations_address
        existing.cluster_nodes_json = nodes_json
        existing.tls_enabled = settings.tls_enabled
        existing.quorum_size = settings.quorum_size
        existing.fencing_epoch = settings.fencing_epoch
        existing.probed_at_ms = settings.probed_at_ms
        existing.updated_at_ms = settings.updated_at_ms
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
        loaded = row_to_broker_settings(row=row)
        return loaded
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
    result = StoredBrokerSettings(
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
    return result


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
            policy=_sync_exchange_policy(),
        )
    except OrchestrationExcept as error:
        if error.code == "orchestration_invalid_payload":
            return "failed: invalid JSON payload"
        return f"unreachable ({error.code})"
    if not is_http_2xx_success(status_code=exchange.status_code):
        return f"failed: HTTP {exchange.status_code}"
    result = summarize_broker_readback(settings=settings, payload=exchange.payload)
    return result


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
            policy=_sync_exchange_policy(),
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
    result = BrokerSettingsResponse(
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
    return result


async def apply_broker_settings_update(
    *,
    session: AsyncSession,
    payload: UpdateBrokerSettingsRequest,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
) -> BrokerSettingsResponse:
    """Validate, persist, forward, and probe a Broker settings update.

    Args:
        session: Open async console database session.
        payload: Update request payload.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
    Return:
        BrokerSettingsResponse with live probe and sync diagnostics.
    """
    try:
        settings = await validate_broker_update(session=session, request=payload)
    except ValueError as error:
        raise console_invalid_error(message=str(error)) from error
    await save_broker_settings(session=session, settings=settings)
    sync_status = await forward_broker_settings(
        settings=settings,
        orchestration_calling=orchestration_calling,
    )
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
    return probed


async def probe_and_save_broker_settings(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
) -> BrokerSettingsResponse:
    """Probe the current persisted Broker topology and record the probe timestamp.

    Args:
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
    Return:
        BrokerSettingsResponse.
    """
    settings = await load_broker_settings(session=session)
    probed = await probe_broker_settings(
        settings=settings,
        sync_status="not requested",
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    await save_broker_settings(
        session=session,
        settings=with_broker_probed_at(settings=settings, probed_at_ms=probed.probed_at_ms),
    )
    return probed


def _parse_recovered_owner_epoch(*, payload: JsonValue, fallback_epoch: int) -> int:
    """Extract monotonic ``ownerEpoch`` from Orchestration recovery response payload.

    Args:
        payload: Parsed JSON value returned by Orchestration.
        fallback_epoch: Current persisted fencing epoch when omitted.
    Return:
        Non-negative recovered fencing epoch.
    """
    parsed_obj = as_json_object(value=payload)
    epoch_val = (
        None if parsed_obj is None else optional_strict_int(value=parsed_obj.get("ownerEpoch"))
    )
    result = epoch_val if epoch_val is not None and epoch_val >= 0 else fallback_epoch
    return result


def _extract_upstream_error_detail(*, payload: JsonValue, status_code: int) -> str:
    """Read upstream error message or synthesize an HTTP status summary.

    Args:
        payload: Parsed JSON error payload returned by Orchestration.
        status_code: HTTP status code returned by Orchestration.
    Return:
        Human-readable error detail string.
    """
    parsed_obj = as_json_object(value=payload)
    upstream_msg = (
        None if parsed_obj is None else optional_non_empty_str(value=parsed_obj.get("message"))
    )
    result = (
        upstream_msg
        if upstream_msg is not None
        else f"Orchestration owner recovery failed (HTTP {status_code})"
    )
    return result


async def recover_and_probe_broker_owner(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    broker_probe_loopback_host: str | None = None,
) -> BrokerSettingsResponse:
    """Trigger operator-authenticated Broker owner resync on Orchestration and refresh probe.

    Args:
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying operator authorization.
        broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
    Return:
        Updated BrokerSettingsResponse with refreshed fencing epoch and probe summary.
    """
    if not orchestration_calling.authorization_present():
        raise console_conflict_error(message="Orchestration operator token is not configured")
    try:
        exchange = await orchestration_calling.execute_json_exchange(
            method="POST",
            path="/internal/v1/broker-config/recover-owner",
            body=None,
            policy=_sync_exchange_policy(),
        )
    except OrchestrationExcept as error:
        raise console_conflict_error(
            message=f"Orchestration unreachable during owner recovery ({error.code})"
        ) from error
    if not is_http_2xx_success(status_code=exchange.status_code):
        detail = _extract_upstream_error_detail(
            payload=exchange.payload,
            status_code=exchange.status_code,
        )
        raise console_conflict_error(message=detail)

    current = await load_broker_settings(session=session)
    recovered_epoch = _parse_recovered_owner_epoch(
        payload=exchange.payload,
        fallback_epoch=current.fencing_epoch,
    )
    updated_settings = replace(
        current,
        fencing_epoch=recovered_epoch,
        updated_at_ms=now_epoch_ms(),
    )
    probed = await probe_broker_settings(
        settings=updated_settings,
        sync_status=f"owner-recovered (epoch=#{recovered_epoch})",
        orchestration_calling=orchestration_calling,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    await save_broker_settings(
        session=session,
        settings=with_broker_probed_at(settings=updated_settings, probed_at_ms=probed.probed_at_ms),
    )
    result = probed
    return result


class ConsoleBrokerApplication:
    """Coordinate Broker topology persistence, live TCP probes, and Orchestration sync."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        orchestration_calling: OrchestrationCalling,
        broker_probe_loopback_host: str | None = None,
    ) -> None:
        """Bind the request-scoped database session and Orchestration caller.

        Args:
            session: Open async console database session.
            orchestration_calling: Shared Orchestration caller carrying pool and authorization.
            broker_probe_loopback_host: Compose-only alias used for loopback TCP probes.
        Return:
            None.
        """
        self._session = session
        self._orchestration_calling = orchestration_calling
        self._broker_probe_loopback_host = broker_probe_loopback_host

    async def read_settings(self) -> BrokerSettingsResponse:
        """Load persisted Broker settings and probe active topology nodes.

        Args:
            None.
        Return:
            BrokerSettingsResponse with live probe and readback diagnostics.
        """
        settings = await load_broker_settings(session=self._session)
        result = await probe_broker_settings(
            settings=settings,
            sync_status="not requested",
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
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
        result = await apply_broker_settings_update(
            session=self._session,
            payload=payload,
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
        )
        return result

    async def probe_settings(self) -> BrokerSettingsResponse:
        """Probe the current persisted Broker topology and record the probe timestamp.

        Args:
            None.
        Return:
            BrokerSettingsResponse with live probe diagnostics.
        """
        result = await probe_and_save_broker_settings(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
        )
        return result

    async def recover_owner(self) -> BrokerSettingsResponse:
        """Resynchronize Orchestration Broker owner authority and refresh topology probe.

        Args:
            None.
        Return:
            BrokerSettingsResponse with updated fencing epoch and recovery status.
        """
        result = await recover_and_probe_broker_owner(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
        )
        return result
