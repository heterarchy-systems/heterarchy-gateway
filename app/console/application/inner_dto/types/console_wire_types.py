"""Closed internal wire TypedDicts for Console upstream sync and JSON-RPC payloads."""

from typing import Literal, NotRequired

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


class RunnerMcpMountPolicyWireDict(TypedDict, total=True, closed=True):
    """Per-run MCP mount policy forwarded to heterarchy-runner POST /v1/runs."""

    server_ids: list[JsonValue]
    require_read_only_mcp: bool


class MountedMcpReceiptItemWireDict(TypedDict, total=True, closed=True):
    """Per-server mount receipt wire dictionary emitted on Runner SSE `started` events."""

    server_id: str
    transport: str
    access_class: str
    read_only_tools: bool
    bridged: bool
    warm_running: bool
    initialized: bool
    tools_count: int | None
    available_tools: list[str]
    last_error: str | None


class MountedMcpExecutionSummaryWireDict(TypedDict, total=True, closed=True):
    """Per-server verified mount and tool-call summary returned on Runner CliRunResponse."""

    server_id: str
    transport: str
    access_class: str
    read_only_tools: bool
    bridged: bool
    warm_running: bool
    initialized: bool
    tools_count: int | None
    available_tools: list[str]
    last_error: str | None
    tool_calls_ok: int
    tool_calls_failed: int
    tools_called: list[str]


class RunMcpExecutionReceiptWireDict(TypedDict, total=True, closed=True):
    """Per-run verified MCP execution receipt returned on Runner CliRunResponse."""

    servers: list[MountedMcpExecutionSummaryWireDict]


class RunnerMcpPinnedToolWireDict(TypedDict, total=True, closed=True):
    """Explicit reviewed tool name/schema/access pin sent to Runner."""

    tool_name: str
    input_schema_hash: str
    access: Literal["READ", "WRITE"]


class RunnerMcpStdioServerWireDict(TypedDict, total=True, closed=True):
    """Stdio MCP server registration payload synced to heterarchy-runner PUT /v1/cli/config."""

    server_id: str
    transport: Literal["stdio"]
    command: str
    args: list[JsonValue]
    access_class: str
    scope: str
    workspace_ids: list[JsonValue]
    enabled: bool
    pinned_tools: NotRequired[list[RunnerMcpPinnedToolWireDict]]


class RunnerMcpHttpServerWireDict(TypedDict, total=True, closed=True):
    """Streamable HTTP MCP server registration payload synced to heterarchy-runner."""

    server_id: str
    transport: Literal["streamable_http"]
    url: str
    access_class: str
    scope: str
    workspace_ids: list[JsonValue]
    enabled: bool
    pinned_tools: NotRequired[list[RunnerMcpPinnedToolWireDict]]


type RunnerMcpServerWireDict = RunnerMcpStdioServerWireDict | RunnerMcpHttpServerWireDict


class RunnerRunEnvContextWireDict(TypedDict, total=True, closed=True):
    """Non-secret workspace context forwarded to heterarchy-runner /v1/runs and /v1/runs/stream."""

    workspace_id: str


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
    env_context: NotRequired[RunnerRunEnvContextWireDict]
    mcp_profile_hash: NotRequired[str]
    mcp_mount_policy: NotRequired[RunnerMcpMountPolicyWireDict]


class RunnerCliConfigWireDict(TypedDict, total=True, closed=True):
    """CLI executable and MCP hub payload sent to heterarchy-runner PUT /v1/cli/config."""

    codex_path: str | None
    agy_path: str | None
    claude_path: str | None
    excluded_build_root: str | None
    mcp_servers: NotRequired[list[JsonValue]]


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
