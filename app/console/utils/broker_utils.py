"""Pure formatting, TCP probing, and ORM conversion helpers for Broker settings."""

import asyncio
import ipaddress

from pydantic import ValidationError

from app.console.application.inner_dto.console_broker_dto import StoredBrokerSettings
from app.console.application.inner_dto.types.console_wire_types import (
    OrchestrationBrokerClusterWireDict,
    OrchestrationBrokerConfigWireDict,
    OrchestrationBrokerNodeWireDict,
    OrchestrationBrokerSingleNodeWireDict,
)
from app.console.database.console_hub_orm import BrokerSettingsORM
from app.console.schema.broker.console_broker_schema import BrokerNodeStatusItem
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    optional_non_empty_str,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.ingredient_element.gateway.console_hub_enums import (
    BrokerTopologyModeEnum,
    ConsoleBrokerBudgetEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json


def derive_topology_quorum(*, mode: str, node_count: int) -> int:
    """Derive the Raft quorum size from the active Broker topology.

    Args:
        mode: Broker topology mode ('single_node' or 'cluster').
        node_count: Number of configured cluster nodes.
    Return:
        Derived quorum count (1 for single_node, majority floor(N/2)+1 for cluster).
    """
    if mode == BrokerTopologyModeEnum.CLUSTER.value:
        cluster_quorum = max(1, (node_count // 2) + 1)
        return cluster_quorum
    result = 1
    return result


def build_broker_node(
    *, node_id: int, broker_address: str, operations_address: str
) -> BrokerNodeStatusItem:
    """Build an unprobed node entry.

    Args:
        node_id: Node identifier.
        broker_address: Broker address.
        operations_address: Operations address.
    Return:
        BrokerNodeStatusItem with unreachable flags.
    """
    result = BrokerNodeStatusItem(
        node_id=node_id,
        broker_address=broker_address,
        operations_address=operations_address,
        broker_reachable=False,
        operations_reachable=False,
        health_ok=False,
    )
    return result


def default_broker_settings() -> StoredBrokerSettings:
    """Return default single-node settings with a three-node cluster template.

    Args:
        None.
    Return:
        Default StoredBrokerSettings.
    """
    result = StoredBrokerSettings(
        mode=BrokerTopologyModeEnum.SINGLE_NODE.value,
        broker_address="127.0.0.1:8811",
        operations_address="127.0.0.1:9811",
        cluster_nodes=(
            build_broker_node(
                node_id=1, broker_address="127.0.0.1:8811", operations_address="127.0.0.1:9811"
            ),
            build_broker_node(
                node_id=2, broker_address="127.0.0.1:8812", operations_address="127.0.0.1:9812"
            ),
            build_broker_node(
                node_id=3, broker_address="127.0.0.1:8813", operations_address="127.0.0.1:9813"
            ),
        ),
        tls_enabled=False,
        quorum_size=derive_topology_quorum(
            mode=BrokerTopologyModeEnum.SINGLE_NODE.value,
            node_count=1,
        ),
        fencing_epoch=int(ConsoleBrokerBudgetEnum.DEFAULT_FENCING_EPOCH),
        probed_at_ms=0,
        updated_at_ms=now_epoch_ms(),
    )
    return result


def row_to_broker_settings(row: BrokerSettingsORM) -> StoredBrokerSettings:
    """Convert a BrokerSettingsORM row into typed immutable settings.

    Args:
        row: SQLAlchemy BrokerSettingsORM row.
    Return:
        StoredBrokerSettings; falls back to the default cluster template when corrupt.
    """
    try:
        parsed_nodes = as_json_array(
            value=decode_json(payload=row.cluster_nodes_json.encode("utf-8"))
        )
        nodes = (
            tuple(BrokerNodeStatusItem.model_validate(item) for item in parsed_nodes)
            if parsed_nodes is not None
            else default_broker_settings().cluster_nodes
        )
    except ValueError, TypeError, ValidationError:
        nodes = default_broker_settings().cluster_nodes
    result = StoredBrokerSettings(
        mode=row.mode,
        broker_address=row.broker_address,
        operations_address=row.operations_address,
        cluster_nodes=nodes,
        tls_enabled=row.tls_enabled,
        quorum_size=row.quorum_size,
        fencing_epoch=row.fencing_epoch,
        probed_at_ms=row.probed_at_ms,
        updated_at_ms=row.updated_at_ms,
    )
    return result


def with_broker_probed_at(
    settings: StoredBrokerSettings,
    *,
    probed_at_ms: int,
) -> StoredBrokerSettings:
    """Create an updated StoredBrokerSettings carrying the new probe timestamp.

    Args:
        settings: Persisted Broker settings snapshot.
        probed_at_ms: Recorded probe epoch milliseconds.
    Return:
        New immutable StoredBrokerSettings instance.
    """
    result = StoredBrokerSettings(
        mode=settings.mode,
        broker_address=settings.broker_address,
        operations_address=settings.operations_address,
        cluster_nodes=settings.cluster_nodes,
        tls_enabled=settings.tls_enabled,
        quorum_size=settings.quorum_size,
        fencing_epoch=settings.fencing_epoch,
        probed_at_ms=probed_at_ms,
        updated_at_ms=settings.updated_at_ms,
    )
    return result


_FORBIDDEN_BROKER_HOSTNAMES: frozenset[str] = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)


def _validate_broker_host(*, host: str, address: str) -> None:
    """Reject link-local, cloud-metadata, unspecified, multicast, or reserved Broker targets.

    Args:
        host: Parsed host or unbracketed IP string.
        address: Raw host:port string for diagnostic messages.
    Return:
        None when the target host is permitted.
    Raises:
        ValueError: Host targets a forbidden metadata/link-local/unspecified/multicast endpoint.
    """
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in host):
        raise ValueError(f"invalid host:port address '{address}'")
    lowered = host.lower().rstrip(".")
    if lowered in _FORBIDDEN_BROKER_HOSTNAMES:
        raise ValueError(f"forbidden broker metadata host '{host}'")
    try:
        parsed_ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if (
        parsed_ip.is_link_local
        or parsed_ip.is_unspecified
        or parsed_ip.is_multicast
        or parsed_ip.is_reserved
    ):
        raise ValueError(f"forbidden broker target IP '{host}'")


def split_host_port(address: str) -> tuple[str, int]:
    """Split host:port (including [ipv6]:port) into components and validate target host safety.

    Args:
        address: Address text.
    Return:
        Tuple of host and port.
    Raises:
        ValueError: The address has no valid port or targets a forbidden host/IP range.
    """
    host, sep, port_text = address.strip().rpartition(":")
    port = int(port_text)
    if not sep or not host or not 0 < port < 65536:
        raise ValueError(f"invalid host:port address '{address}'")
    clean_host = host.strip("[]")
    _validate_broker_host(host=clean_host, address=address)
    result = (clean_host, port)
    return result


def _probe_address(
    *,
    address: str,
    broker_probe_loopback_host: str | None,
) -> str:
    """Translate configured loopback endpoints for the active Gateway runtime.

    Args:
        address: Persisted Broker host and port.
        broker_probe_loopback_host: Optional host alias reachable from Compose Gateway.
    Return:
        Probe-only host and port, preserving non-loopback addresses verbatim.
    """
    if broker_probe_loopback_host is None:
        return address
    host, port = split_host_port(address=address)
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host.lower() == "localhost"
    if is_loopback:
        result = f"{broker_probe_loopback_host}:{port}"
    else:
        result = address
    return result


async def probe_tcp_address(
    address: str,
    *,
    broker_probe_loopback_host: str | None = None,
) -> bool:
    """Check whether a TCP endpoint accepts a connection within the probe timeout.

    Args:
        address: host:port text.
        broker_probe_loopback_host: Optional host alias for configured loopback endpoints.
    Return:
        True when a connection was established.
    """
    probe_timeout_s = ConsoleBrokerBudgetEnum.PROBE_TIMEOUT_MS / 1000.0
    try:
        probe_address = _probe_address(
            address=address,
            broker_probe_loopback_host=broker_probe_loopback_host,
        )
        host, port = split_host_port(address=probe_address)
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=probe_timeout_s
        )
    except OSError, TimeoutError, ValueError:
        return False
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), timeout=probe_timeout_s)
    except OSError, TimeoutError:
        return True
    return True


async def probe_broker_node(
    node: BrokerNodeStatusItem,
    *,
    broker_probe_loopback_host: str | None = None,
) -> BrokerNodeStatusItem:
    """Probe both ports of one node concurrently using structured TaskGroup ownership.

    Args:
        node: Node to probe.
        broker_probe_loopback_host: Optional host alias for configured loopback endpoints.
    Return:
        Node with live reachability flags.
    """
    async with asyncio.TaskGroup() as group:
        broker_task = group.create_task(
            probe_tcp_address(
                address=node.broker_address,
                broker_probe_loopback_host=broker_probe_loopback_host,
            )
        )
        ops_task = group.create_task(
            probe_tcp_address(
                address=node.operations_address,
                broker_probe_loopback_host=broker_probe_loopback_host,
            )
        )
    broker_ok = broker_task.result()
    operations_ok = ops_task.result()
    result = BrokerNodeStatusItem(
        node_id=node.node_id,
        broker_address=node.broker_address,
        operations_address=node.operations_address,
        broker_reachable=broker_ok,
        operations_reachable=operations_ok,
        health_ok=broker_ok and operations_ok,
    )
    return result


def active_broker_nodes(settings: StoredBrokerSettings) -> list[BrokerNodeStatusItem]:
    """Select the nodes of the active topology.

    Args:
        settings: Broker settings.
    Return:
        One node in single_node mode, otherwise every cluster node.
    """
    if settings.mode == BrokerTopologyModeEnum.CLUSTER.value:
        cluster_list = list(settings.cluster_nodes)
        return cluster_list
    result = [
        build_broker_node(
            node_id=1,
            broker_address=settings.broker_address,
            operations_address=settings.operations_address,
        )
    ]
    return result


def format_tcp_probe_detail(
    settings: StoredBrokerSettings,
    probed: list[BrokerNodeStatusItem],
    *,
    healthy: bool,
) -> str:
    """Format a concise diagnostic summary of node TCP reachability checks.

    Args:
        settings: Broker settings being probed.
        probed: Per-node TCP probe results.
        healthy: Overall topology health boolean.
    Return:
        Human-readable TCP probe summary string.
    """
    healthy_count = sum(1 for node in probed if node.health_ok)
    overall = "healthy" if healthy else "unhealthy"
    node_parts: list[str] = []
    for node in probed:
        if node.health_ok:
            node_parts.append(f"node-{node.node_id}=ok")
        else:
            broker_state = "ok" if node.broker_reachable else "down"
            ops_state = "ok" if node.operations_reachable else "down"
            node_parts.append(f"node-{node.node_id}(broker={broker_state},ops={ops_state})")
    nodes_text = ", ".join(node_parts) if node_parts else "none"
    if settings.mode == BrokerTopologyModeEnum.CLUSTER.value:
        cluster_summary = (
            f"TCP probe: {healthy_count}/{len(probed)} nodes healthy "
            f"(overall={overall}, quorum={settings.quorum_size}; {nodes_text})"
        )
        return cluster_summary
    result = (
        f"TCP probe: {healthy_count}/{len(probed)} nodes healthy (overall={overall}; {nodes_text})"
    )
    return result


def format_last_probe_detail(
    *,
    tcp_detail: str,
    sync_status: str,
    readback_status: str,
) -> str:
    """Combine TCP probe and upstream Orchestration broker-config diagnostics.

    Args:
        tcp_detail: TCP probe summary string.
        sync_status: Upstream PUT /internal/v1/broker-config sync status.
        readback_status: Upstream GET /internal/v1/broker-config readback status.
    Return:
        Combined diagnostic string for BrokerSettingsResponse.last_probe_detail.
    """
    result = (
        f"{tcp_detail}; "
        f"upstream /internal/v1/broker-config sync={sync_status}; "
        f"readback={readback_status}"
    )
    return result


def build_orchestration_broker_payload(
    settings: StoredBrokerSettings,
) -> OrchestrationBrokerConfigWireDict:
    """Build the Orchestration broker-config update body.

    Args:
        settings: Broker settings.
    Return:
        camelCase TypedDict payload for PUT /internal/v1/broker-config.
    """
    if settings.mode == BrokerTopologyModeEnum.CLUSTER.value:
        node_entries = [
            OrchestrationBrokerNodeWireDict(
                brokerAddress=node.broker_address,
                operationsAddress=node.operations_address,
            )
            for node in settings.cluster_nodes
        ]
        cluster_payload = OrchestrationBrokerClusterWireDict(nodes=node_entries)
        return cluster_payload
    result = OrchestrationBrokerSingleNodeWireDict(
        brokerAddress=settings.broker_address,
        operationsAddress=settings.operations_address,
    )
    return result


def summarize_broker_readback(settings: StoredBrokerSettings, payload: JsonValue) -> str:
    """Compare an upstream /internal/v1/broker-config response against local settings.

    Args:
        settings: Locally persisted Broker settings.
        payload: Decoded JSON value from GET /internal/v1/broker-config.
    Return:
        Diagnostic readback status string.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        return "failed: unexpected non-object payload"
    upstream_mode = optional_non_empty_str(value=obj.get("mode"))
    upstream_broker = optional_non_empty_str(value=obj.get("brokerAddress"))
    upstream_ops = optional_non_empty_str(value=obj.get("operationsAddress"))
    if upstream_mode is None or upstream_broker is None or upstream_ops is None:
        return "failed: missing broker config fields"

    if settings.mode == BrokerTopologyModeEnum.CLUSTER.value:
        raw_nodes = as_json_array(value=obj.get("nodes"))
        upstream_pairs: list[tuple[str, str]] = []
        if raw_nodes is not None:
            for item in raw_nodes:
                item_obj = as_json_object(value=item)
                if item_obj is None:
                    continue
                node_broker = optional_non_empty_str(value=item_obj.get("brokerAddress"))
                node_ops = optional_non_empty_str(value=item_obj.get("operationsAddress"))
                if node_broker is not None and node_ops is not None:
                    upstream_pairs.append((node_broker, node_ops))
        local_pairs = [(n.broker_address, n.operations_address) for n in settings.cluster_nodes]
        matched = (
            upstream_mode == BrokerTopologyModeEnum.CLUSTER.value and upstream_pairs == local_pairs
        )
    else:
        matched = (
            upstream_mode == BrokerTopologyModeEnum.SINGLE_NODE.value
            and upstream_broker == settings.broker_address
            and upstream_ops == settings.operations_address
        )

    probe_obj = as_json_object(value=obj.get("probe"))
    probe_note = ""
    if probe_obj is not None and isinstance(probe_obj.get("healthy"), bool):
        probe_note = f", upstream_healthy={probe_obj['healthy']}"

    if matched:
        matched_text = f"matched ({upstream_mode} @ {upstream_broker}{probe_note})"
        return matched_text
    result = (
        f"drift (upstream={upstream_mode} @ {upstream_broker}, "
        f"local={settings.mode} @ {settings.broker_address}{probe_note})"
    )
    return result
