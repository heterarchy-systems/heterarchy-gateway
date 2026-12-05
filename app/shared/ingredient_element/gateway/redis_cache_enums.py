"""Enumerations for shared Gateway Redis RESP2 pooling, caching, and coordination."""

from enum import IntEnum, StrEnum


class RedisRespCommandEnum(StrEnum):
    """Canonical RESP2 command verbs issued by shared Gateway Redis infrastructure."""

    AUTH = "AUTH"
    SELECT = "SELECT"
    PING = "PING"
    GET = "GET"
    SET = "SET"
    DEL = "DEL"
    GETDEL = "GETDEL"
    INCR = "INCR"
    EXPIRE = "EXPIRE"
    PEXPIRE = "PEXPIRE"
    TTL = "TTL"
    WATCH = "WATCH"
    UNWATCH = "UNWATCH"
    MULTI = "MULTI"
    EXEC = "EXEC"
    DISCARD = "DISCARD"


class RedisSetOptionEnum(StrEnum):
    """Modifier tokens accepted by Redis SET and EXPIRE commands."""

    EX = "EX"
    PX = "PX"
    NX = "NX"


class RedisKeyPrefixEnum(StrEnum):
    """Canonical key namespace segments shared across Gateway Redis stores."""

    PRODUCTION_ROOT = "heterarchy:"
    SINGLEFLIGHT_LOCK_SUFFIX = ":sf_lock"
    EPHEMERAL_SEGMENT = "ephemeral:"
    RATE_LIMIT_SEGMENT = "ratelimit:"


class RedisPoolBudgetEnum(IntEnum):
    """Bounded concurrency, timeout, and coordination budgets for shared Redis access."""

    DEFAULT_MAX_SIZE = 16
    DEFAULT_CONNECT_TIMEOUT_MS = 1_500
    DEFAULT_COMMAND_TIMEOUT_MS = 2_500
    WRITER_CLOSE_TIMEOUT_MS = 500
    DEFAULT_SINGLEFLIGHT_LOCK_TTL_MS = 10_000
    DEFAULT_SINGLEFLIGHT_POLL_INTERVAL_MS = 75
    DEFAULT_SINGLEFLIGHT_WAIT_BUDGET_MS = 3_000
    LOCK_TOKEN_BYTES = 16
