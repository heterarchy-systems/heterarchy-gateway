"""Closed Redis cache key namespaces and TTL/single-flight budgets for Console CLI endpoints."""

from enum import IntEnum, StrEnum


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
