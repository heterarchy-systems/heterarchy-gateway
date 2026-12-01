"""Closed vocabularies and budgets for Console Hub, Broker settings, and CLI registry."""

from enum import IntEnum, StrEnum


class ConsoleBrokerBudgetEnum(IntEnum):
    """Time and node count budgets for Broker TCP probes and Orchestration sync."""

    PROBE_TIMEOUT_MS = 500
    SYNC_TIMEOUT_MS = 2_000
    DEFAULT_QUORUM_SIZE = 2
    DEFAULT_FENCING_EPOCH = 1
    REQUIRED_CLUSTER_NODES = 3


class BrokerTopologyModeEnum(StrEnum):
    """Supported Broker connection topology modes."""

    SINGLE_NODE = "single_node"
    CLUSTER = "cluster"


BROKER_MODES: tuple[str, ...] = tuple(mode.value for mode in BrokerTopologyModeEnum)


class ConsoleCliBudgetEnum(IntEnum):
    """Time and output budgets for CLI discovery and Orchestration CLI config sync."""

    LOGIN_SHELL_TIMEOUT_MS = 4_000
    PROBE_TIMEOUT_MS = 6_000
    SYNC_TIMEOUT_MS = 2_000
    PROBE_LINE_MAX_CHARS = 200
    QUOTA_TIMEOUT_MS = 8_000
    QUOTA_LINE_MAX_BYTES = 65_536
    QUOTA_MAX_REPLY_LINES = 32
    QUOTA_CLOSE_GRACE_MS = 250


class CliQuotaStateEnum(StrEnum):
    """Availability of the configured host CLI's account quota."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED = "not_configured"


class AntigravityQuotaGroupEnum(StrEnum):
    """Model groups identified by the Antigravity usage bucket IDs."""

    GEMINI = "gemini"
    CLAUDE_GPT_OSS = "claude_gpt_oss"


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
    SWARM = "swarm"
    WORKSPACE = "workspace"


class ConsoleExecutionModeEnum(StrEnum):
    """Supported child execution modes persisted on Console item metadata."""

    DAG = "dag"
    SWARM = "swarm"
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
    DISPATCH_UNKNOWN = "dispatch_unknown"
    SKIPPED = "skipped"


class ScheduleReportStatusEnum(StrEnum):
    """States a desktop execution owner may report for a claimed occurrence."""

    RUN_CREATED = "run_created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    DISPATCH_UNKNOWN = "dispatch_unknown"


class ScheduleComposerRoleEnum(StrEnum):
    """Role names accepted by the scheduled desktop composer roster."""

    COORDINATOR = "COORDINATOR"
    WORKER = "WORKER"
    VERIFIER = "VERIFIER"
    LEADER_CANDIDATE = "LEADER_CANDIDATE"


class ScheduleSlotSelectionModeEnum(StrEnum):
    """Selection policy accepted by scheduled Swarm roster slots."""

    AUTO = "auto"
    MANUAL = "manual"


class ScheduleComposerApprovalModeEnum(StrEnum):
    """Approval modes accepted by a scheduled Swarm composer action."""

    ASK_FOR_APPROVAL = "ask_for_approval"
    APPROVE_FOR_ME = "approve_for_me"
    FULL_ACCESS = "full_access"


class ScheduleExecutionKindEnum(StrEnum):
    """Source execution kinds for schedule occurrence receipts."""

    CHAT = "chat"
    DISCUSSION = "discussion"
    SWARM = "swarm"


class ScheduleSwarmRunNullableWireFieldEnum(StrEnum):
    """Optional run fields normalized when older Rust projections omit nulls."""

    HYBRID_TARGET = "hybridTarget"
    CONVERGED_COMMIT_OID = "convergedCommitOid"
    CONVERGED_TREE_BLAKE3_HEX = "convergedTreeBlake3Hex"
    CONVERGED_DIFF_DIGEST_HEX = "convergedDiffDigestHex"
    SETTLEMENT_REQUEST_ID = "settlementRequestId"


class ScheduleSwarmMemberNullableWireFieldEnum(StrEnum):
    """Optional member fields normalized when older Rust projections omit nulls."""

    PARENT_MEMBER_ID = "parentMemberId"
    WORKTREE_PATH = "worktreePath"
    EXECUTION_PREFERENCE = "executionPreference"
    ACTIVE_SNAPSHOT_ID = "activeSnapshotId"
    LATEST_SNAPSHOT_ID = "latestSnapshotId"
    LATEST_SNAPSHOT_ATTEMPT = "latestSnapshotAttempt"
    PING_PONG_PEER_ID = "pingPongPeerId"
    LAST_OUTPUT_COMMIT_OID = "lastOutputCommitOid"
    LAST_OUTPUT_TREE_BLAKE3_HEX = "lastOutputTreeBlake3Hex"


class ScheduleBudgetEnum(IntEnum):
    """Polling, cron-search, and durable schedule occurrence limits."""

    RUNNER_INTERVAL_MS = 2_000
    DISCUSSION_MONITOR_INTERVAL_MS = 1_000
    EPHEMERAL_WRITE_LEASE_TTL_MS = 3_600_000
    SWARM_TURN_STARTUP_TIMEOUT_MS = 15_000
    SWARM_TURN_EXECUTION_TIMEOUT_MS = 86_400_000
    SWARM_TURN_TERMINATION_GRACE_MS = 5_000
    DISPATCH_UNKNOWN_AFTER_MS = 300_000
    PENDING_RUN_LIMIT = 64
    DUE_SCHEDULE_LIMIT = 64
    CRON_SEARCH_DAYS = 3_294
    REPORT_ERROR_MAX_CHARS = 1_000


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


class ConsoleRuntimeMetaKeyEnum(StrEnum):
    """HubMetaORM keys persisting Console runtime domain and build-root settings."""

    PUBLIC_DOMAIN = "runtime:public_domain"
    EXCLUDED_BUILD_ROOT = "runtime:excluded_build_root"
    UPDATED_AT_MS = "runtime:updated_at_ms"
