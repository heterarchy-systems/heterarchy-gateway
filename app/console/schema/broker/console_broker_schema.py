"""Schemas for Broker connection settings and live TCP probes."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel


class BrokerNodeStatusItem(StrictSchemaModel):
    """Live reachability of one Broker node."""

    node_id: Annotated[int, Field(description="Broker node identifier (1-based).", ge=1)]
    broker_address: Annotated[str, Field(description="Broker client address host:port.")]
    operations_address: Annotated[str, Field(description="Broker operations address.")]
    broker_reachable: Annotated[bool, Field(description="Broker TCP port accepted a connection.")]
    operations_reachable: Annotated[
        bool, Field(description="Operations TCP port accepted a connection.")
    ]
    health_ok: Annotated[bool, Field(description="Both ports are reachable.")]


class BrokerNodeInputItem(ConsoleInputModel):
    """One configured Broker cluster node."""

    node_id: Annotated[int, Field(description="Cluster node identifier.", ge=1, le=64)]
    broker_address: Annotated[
        str, Field(description="Broker client TCP host:port.", min_length=3, max_length=255)
    ]
    operations_address: Annotated[
        str, Field(description="Broker operations TCP host:port.", min_length=3, max_length=255)
    ]


class UpdateBrokerSettingsRequest(ConsoleInputModel):
    """Update the Broker connection mode, addresses and cluster policy."""

    mode: Annotated[
        str,
        Field(description="Topology mode: single_node or cluster.", min_length=1, max_length=32),
    ]
    broker_address: Annotated[
        str, Field(description="Single-node Broker host:port.", min_length=3, max_length=255)
    ]
    operations_address: Annotated[
        str,
        Field(description="Single-node Broker operations host:port.", min_length=3, max_length=255),
    ]
    cluster_nodes: Annotated[
        tuple[BrokerNodeInputItem, ...],
        Field(description="Optional cluster node endpoints."),
    ] = ()
    tls_enabled: Annotated[bool, Field(description="Whether TLS transport is enabled.")] = False
    quorum_size: Annotated[
        int | None,
        Field(
            description=(
                "Optional cluster health quorum override (derived from active topology "
                "when omitted: 1 for single_node, 2 for 3-node cluster)."
            ),
            ge=1,
            le=64,
        ),
    ] = None
    fencing_epoch: Annotated[
        int | None,
        Field(
            description=(
                "Optional monotonic fencing epoch override for cluster mode "
                "(derived from persisted topology state when omitted)."
            ),
            ge=0,
        ),
    ] = None


class BrokerSettingsResponse(StrictSchemaModel):
    """Persisted Broker settings plus the latest live probe."""

    mode: Annotated[str, Field(description="single_node or cluster.")]
    broker_address: Annotated[str, Field(description="Single-node Broker address.")]
    operations_address: Annotated[str, Field(description="Single-node operations address.")]
    tls_enabled: Annotated[bool, Field(description="Whether TLS is required.")]
    quorum_size: Annotated[int, Field(description="Cluster health quorum.", ge=1)]
    fencing_epoch: Annotated[int, Field(description="Cluster fencing epoch.", ge=0)]
    healthy: Annotated[bool, Field(description="Overall health of the active topology.")]
    probed_at_ms: Annotated[int, Field(description="Probe epoch milliseconds.", ge=0)]
    nodes: Annotated[list[BrokerNodeStatusItem], Field(description="Active node probes.")]
    updated_at_ms: Annotated[int, Field(description="Settings update epoch ms.", ge=0)]
    orchestration_sync_status: Annotated[
        str, Field(description="Result of forwarding the topology to Orchestration.")
    ]
    last_probe_detail: Annotated[
        str,
        Field(
            description=(
                "Diagnostic summary of TCP probe results and upstream Orchestration "
                "/internal/v1/broker-config sync/readback status."
            )
        ),
    ]
