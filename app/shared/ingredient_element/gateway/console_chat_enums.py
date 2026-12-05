"""Gateway-owned console CLI chat provider, execution result, and budget vocabulary."""

from enum import IntEnum, StrEnum


class ConsoleCliProviderEnum(StrEnum):
    """Supported standard local CLI providers for the console chat."""

    CODEX = "codex"
    AGY = "agy"
    CLAUDE = "claude"


class ConsoleDiscussionRoleEnum(StrEnum):
    """Closed participant roles inside multi-round Discussion Arena templates."""

    A = "a"
    MODERATOR = "moderator"
    B = "b"
    C = "c"
    D = "d"
    E = "e"


class ConsoleChatApprovalModeEnum(StrEnum):
    """CLI execution permission and sandbox policy for console chat turns."""

    READ_ONLY = "read-only"
    WORKSPACE_WRITE = "workspace-write"
    FULL_ACCESS = "full-access"


class ConsoleChatExecutionStatusEnum(StrEnum):
    """Outcome of one selected local CLI chat turn."""

    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class ConsoleChatErrorCodeEnum(StrEnum):
    """Stable local CLI chat failure categories returned to the console."""

    CLI_NOT_FOUND = "cli_not_found"
    CLI_AUTH_REQUIRED = "cli_auth_required"
    CLI_ROUTE_UNAVAILABLE = "cli_route_unavailable"
    CLI_TIMEOUT = "cli_timeout"
    CLI_FAILED = "cli_failed"
    CLI_OUTPUT_MISSING = "cli_output_missing"
    CLI_OUTPUT_LIMIT = "cli_output_limit"
    CLI_BUSY = "cli_busy"


class ConsoleChatSseEventEnum(StrEnum):
    """Closed SSE event names emitted by the live Console CLI chat stream."""

    STARTED = "started"
    CLI_EVENT = "cli_event"
    FINAL = "final"


class ConsoleChatActionKindEnum(StrEnum):
    """Normalized live CLI activity categories projected from JSONL events."""

    SEARCH = "search"
    FILES = "files"
    THINKING = "thinking"
    WRITING = "writing"
    TOOL = "tool"
    LIFECYCLE = "lifecycle"


class ConsoleChatBudgetEnum(IntEnum):
    """Bounded byte, count, and time budgets for local CLI console chat execution."""

    HISTORY_LIMIT = 200
    CONTEXT_MESSAGE_LIMIT = 20
    CONTEXT_CHARACTER_LIMIT = 120_000
    CLI_PROMPT_MAX_UTF8_BYTES = 220_000
    STREAM_HEARTBEAT_SECONDS = 15
    CHAT_STDOUT_LIMIT_BYTES = 8 * 1024 * 1024
    CHAT_STDERR_LIMIT_BYTES = 64 * 1024
    CHAT_MAX_EVENTS = 512
    CHAT_REPLY_LIMIT_CHARS = 256_000
    CHAT_SUMMARY_LIMIT_CHARS = 16_000
    CHAT_CAPTURE_READ_BYTES = 64 * 1024
    CHAT_STREAM_READER_LIMIT = 128 * 1024
    CHAT_CLEANUP_GRACE_MS = 500
    CHAT_CONCURRENCY_LIMIT = 2
    SKILL_CONTENT_MAX_CHARS = 4_000
    SKILL_CONTEXT_TOTAL_MAX_CHARS = 12_000
    WORKSPACE_PATH_MAX_CHARS = 1_024
    STREAM_LIVE_TEXT_PREVIEW_CHARS = 16_000
    STREAM_LIVE_DETAIL_CHARS = 240
    STREAM_QUEUE_MAX_EVENTS = 256
