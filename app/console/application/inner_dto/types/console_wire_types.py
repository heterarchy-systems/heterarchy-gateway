"""Closed internal wire TypedDicts for Console upstream sync and JSON-RPC payloads."""

from typing_extensions import TypedDict

from app.shared.types.base_types import JsonValue


class OrchestrationBrokerNodeWireDict(TypedDict, total=True, closed=True):
    """One Broker cluster node entry sent to Orchestration /internal/v1/broker-config."""

    brokerAddress: str
    operationsAddress: str


class OrchestrationBrokerClusterWireDict(TypedDict, total=True, closed=True):
    """Cluster-mode Broker payload sent to Orchestration /internal/v1/broker-config."""

    nodes: list[OrchestrationBrokerNodeWireDict]


class OrchestrationBrokerSingleNodeWireDict(TypedDict, total=True, closed=True):
    """Single-node Broker payload sent to Orchestration /internal/v1/broker-config."""

    brokerAddress: str
    operationsAddress: str


type OrchestrationBrokerConfigWireDict = (
    OrchestrationBrokerClusterWireDict | OrchestrationBrokerSingleNodeWireDict
)


class OrchestrationCliConfigWireDict(TypedDict, total=True, closed=True):
    """CLI binary configuration payload sent to Orchestration /internal/v1/cli-config."""

    codexBinary: str
    agyBinary: str
    claudeBinary: str
    jsonStream: bool
    excludedBuildRoot: str | None
    codexEnabled: bool
    agyEnabled: bool
    claudeEnabled: bool


class OrchestrationCliEnabledWireDict(TypedDict, total=True, closed=True):
    """Per-CLI enable/disable flags sent to Orchestration /internal/v1/cli-config."""

    codexEnabled: bool
    agyEnabled: bool
    claudeEnabled: bool


class OrchestrationExcludedBuildRootWireDict(TypedDict, total=True, closed=True):
    """Excluded build root update payload sent to Orchestration /internal/v1/cli-config."""

    excludedBuildRoot: str


class RunnerRunRequestWireDict(TypedDict, total=True, closed=True):
    """CLI execution payload sent to heterarchy-runner /v1/runs and /v1/runs/stream."""

    run_id: str
    provider: str
    binary_override: str | None
    model_id: str
    effect: str
    workspace_path: str | None
    approval_mode: str
    enable_web_search: bool
    prompt: str
    timeout_ms: int | None
    image_paths: list[JsonValue]


class RunnerCliConfigWireDict(TypedDict, total=True, closed=True):
    """CLI executable override payload sent to heterarchy-runner PUT /v1/cli/config."""

    codex_path: str | None
    agy_path: str | None
    claude_path: str | None
    excluded_build_root: str | None


class McpStatusSummaryWireDict(TypedDict, total=True, closed=True):
    """Live Heterarchy status dictionary serialized by the heterarchy_status MCP tool."""

    workspace_id: str
    teams_count: int
    leaders: list[str]
    open_elections_count: int
    open_proposals_count: int
    schedules_count: int
    enabled_schedules_count: int
    skill_packages: list[str]
    broker_mode: str
    broker_address: str


class OAuthAuthorizedReceiptWireDict(TypedDict, total=True, closed=True):
    """Direct JSON authorization receipt when no redirect_uri is supplied."""

    status: str
    code: str
    state: str
    message: str


class OAuthErrorWireDict(TypedDict, total=True, closed=True):
    """RFC 6749 OAuth 2.0 token error response body."""

    error: str
    error_description: str


class ChatTranscriptMessageWireDict(TypedDict, total=True, closed=True):
    """One prior chat turn embedded in the bounded CLI context transcript."""

    role: str
    content: str


class ScopeProvisionIntentWireDict(TypedDict, total=True, closed=True):
    """Closed JSON-ready representation of one durable scope provisioning intent record."""

    schema_version: int
    project_id: str
    attempt_id: str
    status: str
    stage: str
    host_path: str
    input_digest: str
    location_id: str | None
    location_revision: int | None
    workspace_id: str | None
    workspace_revision: int | None
    locator: str | None
    orchestration_request_id: str | None
    expected_scope_revision: int | None
    scope_revision: int | None
    generation: int | None
    delete_requested: bool
    uncertain_reason: str | None
    created_at_ms: int
    updated_at_ms: int
