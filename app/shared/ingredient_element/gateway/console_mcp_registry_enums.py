"""Closed vocabularies and role-scope policy constants for R2 unified MCP catalog BFF."""

from enum import IntEnum, StrEnum


class McpRegistryTransportEnum(StrEnum):
    """Closed MCP transport modes managed by the Heterarchy Runner MCP hub."""

    STDIO = "stdio"
    STREAMABLE_HTTP = "streamable_http"


class McpAccessClassEnum(StrEnum):
    """Closed capability risk classifications enforced on registered MCP servers."""

    READ_ONLY = "read_only"
    WRITE_CAPABLE = "write_capable"


class McpToolAccessEnum(StrEnum):
    """Reviewed per-tool access level matching Runner's pin contract."""

    READ = "READ"
    WRITE = "WRITE"


class McpScopeEnum(StrEnum):
    """Closed workspace applicability tiers for pre-registered unified MCP servers."""

    GLOBAL = "global"
    WORKSPACE = "workspace"


class McpRunnerSyncStatusEnum(StrEnum):
    """Current-request status for applying the saved MCP snapshot to Runner."""

    NOT_CHECKED = "not_checked"
    APPLIED = "applied"
    PENDING = "pending"


class McpDiagnosticProbeStatusEnum(StrEnum):
    """Closed result statuses for one manually requested Runner MCP probe."""

    READY = "ready"
    AUTH_PENDING = "auth_pending"
    UNVERIFIED = "unverified"
    UNAVAILABLE = "unavailable"
    NOT_SYNCED = "not_synced"
    DISABLED = "disabled"


class McpDiscoverySourceEnum(StrEnum):
    """Origin categories surfaced by local and workspace MCP auto-discovery."""

    HETERARCHY_BUILTIN = "heterarchy_builtin"
    CODEX_GLOBAL = "codex_global"
    CLAUDE_GLOBAL = "claude_global"
    ANTIGRAVITY_GLOBAL = "antigravity_global"
    WORKSPACE_CONFIG = "workspace_config"


class McpCliEngineTargetEnum(StrEnum):
    """Supported host CLI configuration targets for unified MCP synchronization."""

    CODEX = "codex"
    CLAUDE = "claude"
    GEMINI = "gemini"


class McpRoleScopeTargetEnum(StrEnum):
    """Target execution surfaces requesting a role-filtered MCP mount set."""

    CHAT = "chat"
    COORDINATOR = "COORDINATOR"
    RESEARCHER = "RESEARCHER"
    WORKER = "WORKER"
    HELPER = "HELPER"
    REVIEWER = "REVIEWER"
    VERIFIER = "VERIFIER"
    SYNTHESIZER = "SYNTHESIZER"


READ_ONLY_MCP_ROLES: tuple[McpRoleScopeTargetEnum, ...] = (
    McpRoleScopeTargetEnum.COORDINATOR,
    McpRoleScopeTargetEnum.RESEARCHER,
    McpRoleScopeTargetEnum.REVIEWER,
    McpRoleScopeTargetEnum.VERIFIER,
    McpRoleScopeTargetEnum.SYNTHESIZER,
)

FORBIDDEN_MCP_ENV_KEYS: tuple[str, ...] = (
    "DYLD_FORCE_FLAT_NAMESPACE",
    "DYLD_FRAMEWORK_PATH",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH",
    "HETERARCHY_MCP_BRIDGE_TOKEN",
    "HOME",
    "LD_AUDIT",
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "PATH",
    "TMPDIR",
)


class ConsoleMcpRegistryBudgetEnum(IntEnum):
    """Bounded payload limits for pre-registered unified MCP catalog operations."""

    MAX_SERVERS = 64
    MAX_SERVER_ID_CHARS = 64
    MAX_DISPLAY_NAME_CHARS = 160
    MAX_COMMAND_CHARS = 512
    MAX_ARGS = 32
    MAX_ARG_CHARS = 512
    MAX_URL_CHARS = 1024
    MAX_ENV_KEYS = 32
    MAX_DESCRIPTION_CHARS = 400
    MAX_WORKSPACE_IDS = 32
    MAX_PINNED_TOOLS = 256
    MAX_MCP_TOOL_NAME_CHARS = 128
    MAX_DISCOVERY_CANDIDATES = 128
    MAX_SOURCE_PATH_CHARS = 1024
    RUNNER_MAX_MCP_SERVERS = 32
