"""Internal immutable DTO for persisted Console Broker settings."""

from dataclasses import dataclass

from app.console.schema.broker.console_broker_schema import BrokerNodeStatusItem


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredBrokerSettings:
    """Broker settings row persisted in PostgreSQL."""

    mode: str
    broker_address: str
    operations_address: str
    cluster_nodes: tuple[BrokerNodeStatusItem, ...]
    tls_enabled: bool
    quorum_size: int
    fencing_epoch: int
    probed_at_ms: int
    updated_at_ms: int
