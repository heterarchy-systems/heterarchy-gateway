"""Closed vocabularies and budgets for Console Hub, Broker settings, and CLI registry."""

from enum import IntEnum, StrEnum


class ConsoleBrokerBudgetEnum(IntEnum):
    """Time and node count budgets for Broker TCP probes and Orchestration sync."""

    PROBE_TIMEOUT_MS = 500
    SYNC_TIMEOUT_MS = 2_000
    DEFAULT_FENCING_EPOCH = 1
    REQUIRED_CLUSTER_NODES = 3
    PROBE_CACHE_TTL_SECONDS = 10


class BrokerTopologyModeEnum(StrEnum):
    """Supported Broker connection topology modes."""

    SINGLE_NODE = "single_node"
    CLUSTER = "cluster"


BROKER_MODES: tuple[str, ...] = tuple(mode.value for mode in BrokerTopologyModeEnum)


class ConsoleCliBudgetEnum(IntEnum):
    """Time budgets for Orchestration CLI config sync."""

    SYNC_TIMEOUT_MS = 2_000


class CliQuotaStateEnum(StrEnum):
    """Availability of the configured host CLI's account quota."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED = "not_configured"


class AntigravityQuotaGroupEnum(StrEnum):
    """Model groups identified by the Antigravity usage bucket IDs."""

    GEMINI = "gemini"
    CLAUDE_GPT_OSS = "claude_gpt_oss"


class ClaudeQuotaBucketEnum(StrEnum):
    """Model quota buckets reported by Claude Code CLI `/usage`."""

    ALL_MODELS = "all_models"
    FABLE = "fable"
    SONNET = "sonnet"
    OPUS = "opus"


class CliResolutionSourceEnum(StrEnum):
    """How a CLI executable path was resolved."""

    CONFIGURED = "configured"
    PATH = "path"
    LOGIN_SHELL = "login_shell"
    KNOWN_DIR = "known_dir"
    CONFIGURED_INVALID = "configured_invalid"
    NOT_FOUND = "not_found"


class CliLoginStateEnum(StrEnum):
    """Probed authentication state of a local CLI."""

    LOGGED_IN = "logged_in"
    LOGGED_OUT = "logged_out"
    UNKNOWN = "unknown"


class ConsoleItemKindEnum(StrEnum):
    """Categories of console items that support rename, favorite, and deletion metadata."""

    THREAD = "thread"
    DAG = "dag"
    DISCUSSION = "discussion"
    WORKSPACE = "workspace"


class ConsoleFolderItemKindEnum(StrEnum):
    """Console record kinds that support user folders, drag-and-drop filing, and bulk deletion."""

    DAG = "dag"
    DISCUSSION = "discussion"


class CeoExecutiveReportKindEnum(StrEnum):
    """Categories of executive reports displayed in the Organization CEO Room inbox."""

    EXECUTIVE_REPORT = "EXECUTIVE_REPORT"
    CEO_ARBITRATION = "CEO_ARBITRATION"
    DAG_SUMMARY = "DAG_SUMMARY"


class CeoChatMessageRoleEnum(StrEnum):
    """Message author roles in the 1:1 Organization CEO Executive Chat."""

    USER = "user"
    ASSISTANT = "assistant"


class ConsoleExecutionModeEnum(StrEnum):
    """Supported child execution modes persisted on Console item metadata."""

    DAG = "dag"
    CHAT = "chat"


class ScheduleOccurrenceStatusEnum(StrEnum):
    """Durable states of an admitted local scheduled occurrence."""

    WAITING_EXECUTOR = "waiting_executor"
    DISPATCHING = "dispatching"
    RUN_CREATED = "run_created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    PARKED = "parked"
    DISPATCH_UNKNOWN = "dispatch_unknown"
    SKIPPED = "skipped"


class ScheduleReportStatusEnum(StrEnum):
    """States a desktop execution owner may report for a claimed occurrence."""

    RUN_CREATED = "run_created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    PARKED = "parked"
    DISPATCH_UNKNOWN = "dispatch_unknown"


class ScheduleOnParkedPolicyEnum(StrEnum):
    """Policy governing subsequent cron ticks when an earlier occurrence is parked."""

    SKIP = "skip"
    CONTINUE = "continue"
    SAFE_MODE_TICK = "safe_mode_tick"


class ScheduleLivenessPromptTagEnum(StrEnum):
    """Prompt tags that mark defensive schedule execution modes."""

    SAFE_MODE_TICK = "[SAFE_MODE_TICK]"


class ScheduleProviderUnavailableTokenEnum(StrEnum):
    """Provider outage phrases accepted in executor occurrence failure reports."""

    PROVIDER_UNAVAILABLE = "provider unavailable"
    ALL_PROVIDERS = "all providers"
    NO_HEALTHY_PROVIDER = "no healthy provider"
    SUSPENDED_QUOTA = "suspended_quota"
    QUOTA_EXHAUSTED = "quota exhausted"
    RATE_LIMIT = "rate limit"
    SERVICE_UNAVAILABLE = "service unavailable"


class ScheduleTier0PromptTagEnum(StrEnum):
    """Prompt tags for periodic audits and zero-cost schedule skips."""

    FORCED_FULL_AUDIT = "[TIER0_FORCED_FULL_AUDIT]"
    ZERO_COST_SKIP = "[TIER0_ZERO_COST_SKIP]"


class ScheduleTier0WindowEnum(StrEnum):
    """Time windows used by the closed Tier-0 market delta map."""

    ONE_HOUR = "1h"
    ONE_DAY = "24h"
    ONE_WEEK = "7d"


class ScheduleTier0StateMapEnum(StrEnum):
    """Top-level Tier-0 schedule state maps used by triage."""

    THRESHOLDS_BPS = "thresholds_bps"
    WINDOWS_BPS = "windows_bps"


class ScheduleTier0CompletionTokenEnum(StrEnum):
    """Recognized no-op outcomes that satisfy a forced Tier-0 audit."""

    NO_TRADE = "NO_TRADE"
    SAFE_NO_OP = "SAFE_NO_OP"


class ScheduleTier0TriageReasonEnum(StrEnum):
    """Closed reasons returned by the deterministic Tier-0 schedule gate."""

    FORCED_FULL_AUDIT_CADENCE = "forced_full_audit_cadence"
    ACTIVE_ESCALATION_OR_DEADMAN = "active_escalation_or_deadman"
    NO_TIER0_OBSERVATIONS = "no_tier0_observations"
    INCOMPLETE_TIER0_WINDOWS = "incomplete_tier0_windows"
    ALL_WINDOWS_BELOW_THRESHOLD = "all_windows_below_threshold"
    WINDOW_THRESHOLD_BREACHED = "window_threshold_breached"


class ScheduleComposerRoleEnum(StrEnum):
    """Role names accepted by the scheduled and Console desktop composer roster."""

    COORDINATOR = "COORDINATOR"
    RESEARCHER = "RESEARCHER"
    WORKER = "WORKER"
    REVIEWER = "REVIEWER"
    VERIFIER = "VERIFIER"
    SYNTHESIZER = "SYNTHESIZER"
    LEADER_CANDIDATE = "LEADER_CANDIDATE"


class ScheduleSlotSelectionModeEnum(StrEnum):
    """Selection policy accepted by scheduled DAG-run roster slots."""

    AUTO = "auto"
    MANUAL = "manual"


class ScheduleComposerApprovalModeEnum(StrEnum):
    """Approval modes accepted by a scheduled DAG-run composer action."""

    ASK_FOR_APPROVAL = "ask_for_approval"
    APPROVE_FOR_ME = "approve_for_me"
    FULL_ACCESS = "full_access"


class ScheduleExecutionKindEnum(StrEnum):
    """Source execution kinds for schedule occurrence receipts."""

    CHAT = "chat"
    DISCUSSION = "discussion"
    DAG = "dag"


class ScheduleCreatorKindEnum(StrEnum):
    """Origin categories identifying who created a schedule intent."""

    USER = "user"
    AGENT_MCP = "agent_mcp"
    DISCUSSION_HANDOFF = "discussion_handoff"


class ScheduleApprovalStateEnum(StrEnum):
    """Autonomous or CEO governance approval states for a schedule."""

    APPROVED = "approved"
    PENDING_CEO_APPROVAL = "pending_ceo_approval"
    REJECTED = "rejected"


class ScheduleApprovalDecisionEnum(StrEnum):
    """Operator CEO decisions for schedules awaiting approval."""

    APPROVE = "approve"
    REJECT = "reject"


class ScheduleOccurrenceResolutionEnum(StrEnum):
    """Manual operator resolutions for an interrupted dispatch_unknown occurrence."""

    MARK_FAILED = "mark_failed"
    MARK_COMPLETED = "mark_completed"


class ScheduleBudgetEnum(IntEnum):
    """Polling, cron-search, and durable schedule occurrence limits."""

    RUNNER_INTERVAL_MS = 2_000
    DISCUSSION_MONITOR_INTERVAL_MS = 1_000
    EPHEMERAL_WRITE_LEASE_TTL_MS = 3_600_000
    DAG_RUN_TURN_STARTUP_TIMEOUT_MS = 15_000
    DAG_RUN_TURN_EXECUTION_TIMEOUT_MS = 86_400_000
    DAG_RUN_TURN_TERMINATION_GRACE_MS = 5_000
    DISPATCH_UNKNOWN_AFTER_MS = 300_000
    PENDING_RUN_LIMIT = 64
    DUE_SCHEDULE_LIMIT = 64
    CRON_SEARCH_DAYS = 3_294
    REPORT_ERROR_MAX_CHARS = 1_000
    MAX_CONCURRENT_EXECUTIONS = 8
    MIN_AUTONOMOUS_WRITE_CRON_INTERVAL_MS = 3_600_000
    RECENT_OCCURRENCES_LIMIT = 10
    RESULT_SUMMARY_MAX_CHARS = 2_500
    CHAT_RESULT_SUMMARY_MAX_CHARS = 2_000
    APPROVED_OVERDUE_ONCE_DELAY_MS = 5_000


class ConsoleMcpClientEnum(StrEnum):
    """Client owners for discovered MCP servers and skills."""

    CODEX = "codex"
    ANTIGRAVITY = "antigravity"


class McpTargetClientEnum(StrEnum):
    """Target client scopes when registering or updating an MCP server connection."""

    BOTH = "both"
    CODEX = "codex"
    ANTIGRAVITY = "antigravity"


class McpTransportKindEnum(StrEnum):
    """Supported MCP server transport classifications."""

    HTTP = "http"
    STDIO = "stdio"
    PLUGIN = "plugin"
    URL = "url"
    TUNNEL = "tunnel"


HTTP_MCP_TRANSPORTS: tuple[str, ...] = (
    McpTransportKindEnum.URL.value,
    McpTransportKindEnum.TUNNEL.value,
    McpTransportKindEnum.HTTP.value,
)


class McpAuthKindEnum(StrEnum):
    """Display authentication modes for cataloged MCP servers."""

    HTTP = "HTTP"
    NONE = "None"
    OAUTH = "OAuth"
    BEARER = "Bearer"


class ConsoleHubBudgetEnum(IntEnum):
    """Scanning, formatting, and identifier budgets for Console Hub discovery and storage."""

    FRONTMATTER_SCAN_LINES = 60
    DESCRIPTION_MAX_CHARS = 240
    TOOL_DESCRIPTION_MAX_CHARS = 180
    SCHEMA_INSPECT_MAX_FILES = 5
    SCHEMA_PREVIEW_TOOL_COUNT = 4
    SCHEMA_COMPACT_TOOL_THRESHOLD = 3
    SCHEDULE_ID_HEX_LENGTH = 10
    MCP_DISCOVERY_CACHE_TTL_SECONDS = 45
    MCP_FINGERPRINT_MAX_ENTRIES = 1_024


class ConsoleCacheKeyPrefixEnum(StrEnum):
    """Logical Redis cache key prefixes owned by Console probes and discovery."""

    BROKER_READ = "console:broker:read:"
    MCP_DISCOVERY = "mcp:discovery:"


class ConsoleRuntimeMetaKeyEnum(StrEnum):
    """HubMetaORM keys persisting Console runtime domain and build-root settings."""

    PUBLIC_DOMAIN = "runtime:public_domain"
    EXCLUDED_BUILD_ROOT = "runtime:excluded_build_root"
    UPDATED_AT_MS = "runtime:updated_at_ms"


class ScopeProvisionIntentStatusEnum(StrEnum):
    """Durable lifecycle states for a Console project scope provisioning attempt."""

    IN_FLIGHT = "IN_FLIGHT"
    CONFIRMED = "CONFIRMED"
    UNCERTAIN = "UNCERTAIN"


class ScopeProvisionStageEnum(StrEnum):
    """Execution phase recorded in a durable scope provisioning intent record."""

    PRE_FORGE = "pre_forge"
    FORGE_LOCATION = "forge_location"
    FORGE_WORKSPACE = "forge_workspace"
    ORCHESTRATION_REGISTER = "orchestration_register"
    ORCHESTRATION_VERIFY = "orchestration_verify"
    CONFIRMED = "confirmed"


class ScopeIntentUncertainReasonEnum(StrEnum):
    """Sanitized closed reason codes explaining why a provisioning attempt ended UNCERTAIN."""

    FORGE_UNCONFIRMED = "forge_unconfirmed"
    FORGE_READBACK_MISMATCH = "forge_readback_mismatch"
    FORGE_TIMEOUT = "forge_timeout"
    FORGE_TRANSPORT_ERROR = "forge_transport_error"
    FORGE_UPSTREAM_ERROR = "forge_upstream_error"
    ORCHESTRATION_TIMEOUT = "orchestration_timeout"
    ORCHESTRATION_TRANSPORT_ERROR = "orchestration_transport_error"
    ORCHESTRATION_UPSTREAM_ERROR = "orchestration_upstream_error"
    ORCHESTRATION_READBACK_MISSING = "orchestration_readback_missing"
    ORCHESTRATION_READBACK_MISMATCH = "orchestration_readback_mismatch"
    ORCHESTRATION_REPLAY_UNCONFIRMED = "orchestration_replay_unconfirmed"
    PROJECT_DELETED_DURING_PROVISIONING = "project_deleted_during_provisioning"
    WORKSPACE_TOMBSTONED = "workspace_tombstoned"
    DELAYED_COMMIT_AFTER_DELETE = "delayed_commit_after_delete"
    HOST_PATH_CHANGED = "host_path_changed"
    REQUEST_CANCELLED = "request_cancelled"
    UNEXPECTED_ERROR = "unexpected_error"
