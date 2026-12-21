"""Closed state vocabularies and cache budgets for Console CLI contracts."""

from enum import IntEnum, StrEnum


class RunnerCliQuotaStateEnum(StrEnum):
    """Runner quota states normalized by the Gateway public contract."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED = "not_configured"
    UNREPORTED = "unreported"
    LIMITED = "limited"
    ERROR = "error"


class CliQuotaIssueEnum(StrEnum):
    """Provider-local observation detail outside the stable three-state quota contract."""

    UNREPORTED = "unreported"
    LIMITED = "limited"
    ERROR = "error"
    INVALID = "invalid"


class CliErrorCodeEnum(StrEnum):
    """Stable Runner CLI execution error codes forwarded with quota observations."""

    CLI_BUSY = "CLI_BUSY"
    CLI_NOT_FOUND = "CLI_NOT_FOUND"
    CLI_AUTH_REQUIRED = "CLI_AUTH_REQUIRED"
    CLI_ROUTE_UNAVAILABLE = "CLI_ROUTE_UNAVAILABLE"
    CLI_RATE_LIMITED = "CLI_RATE_LIMITED"
    CLI_QUOTA_EXHAUSTED = "CLI_QUOTA_EXHAUSTED"
    CLI_TIMEOUT = "CLI_TIMEOUT"
    CLI_OUTPUT_LIMIT = "CLI_OUTPUT_LIMIT"
    CLI_OUTPUT_MISSING = "CLI_OUTPUT_MISSING"
    CLI_CANCELLED = "CLI_CANCELLED"
    CLI_INVALID_WORKSPACE = "CLI_INVALID_WORKSPACE"
    CLI_FAILED = "CLI_FAILED"


class CliCacheKeyEnum(StrEnum):
    """Canonical Redis logical key prefixes and generation key for Console CLI caching."""

    QUOTAS_PREFIX = "cli:quotas:"
    SETTINGS_PREFIX = "cli:settings:"
    CACHE_GENERATION_KEY = "cli:cache_gen"


class CliCacheBudgetEnum(IntEnum):
    """Positive TTL and single-flight lock/wait budgets for Console CLI Redis caches."""

    QUOTAS_TTL_SECONDS = 45
    QUOTAS_LOCK_TTL_MS = 10_000
    QUOTAS_WAIT_BUDGET_MS = 8_500
    SETTINGS_TTL_SECONDS = 30
    SETTINGS_LOCK_TTL_MS = 10_000
    SETTINGS_WAIT_BUDGET_MS = 8_500
    GENERATION_TTL_SECONDS = 86_400
    GENERATION_TOKEN_BYTES = 8
