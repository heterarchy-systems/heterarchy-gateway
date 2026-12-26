"""Atomic Redis single-use secret consumption (GETDEL) and fixed-window rate limiting."""

import logging
from typing import NamedTuple

from app.shared.ingredient_element.gateway.redis_cache_enums import (
    RedisKeyPrefixEnum,
    RedisRespCommandEnum,
    RedisSetOptionEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import RedisRespError, require_positive_int

_LOGGER = logging.getLogger(__name__)


class RedisRateLimitDecision(NamedTuple):
    """Typed outcome of one bounded Redis rate-limit window evaluation."""

    allowed: bool
    current_count: int
    retry_after_seconds: int


def _format_segment_key(
    *,
    pool: RedisConnectionPool,
    segment: RedisKeyPrefixEnum,
    key: str,
) -> str:
    """Validate a logical key and prepend the pool namespace plus functional segment.

    Args:
        pool: Bounded RedisConnectionPool owning the root key prefix.
        segment: Functional namespace segment (e.g. ``ephemeral:`` or ``ratelimit:``).
        key: Non-empty logical key string.
    Return:
        Fully qualified namespaced Redis wire key.
    """
    cleaned = key.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Redis key must be non-empty without NUL bytes")
    segment_text = str(segment)
    scoped = cleaned if cleaned.startswith(segment_text) else f"{segment_text}{cleaned}"
    result = pool.format_key(key=scoped)
    return result


async def _store_secret_in_pool(
    *,
    pool: RedisConnectionPool,
    secret_key: str,
    value: str,
    ttl_seconds: int,
) -> bool:
    """Store a single-use ephemeral token with a mandatory positive EX TTL.

    Args:
        pool: Bounded RedisConnectionPool.
        secret_key: Namespaced ephemeral token Redis key.
        value: UTF-8 serialized token payload.
        ttl_seconds: Validated positive TTL in seconds.
    Return:
        True when Redis stored the token, otherwise False.
    """
    reply = await pool.execute_command(
        parts=(
            RedisRespCommandEnum.SET,
            secret_key,
            value,
            RedisSetOptionEnum.EX,
            str(ttl_seconds),
        ),
        timeout_seconds=None,
    )
    result = reply == "OK"
    return result


async def _consume_via_multi_get_del(
    *,
    pool: RedisConnectionPool,
    secret_key: str,
) -> str | None:
    """Atomically read and delete a key via MULTI/GET/DEL/EXEC when GETDEL is unavailable.

    Args:
        pool: Bounded RedisConnectionPool.
        secret_key: Namespaced ephemeral token Redis key.
    Return:
        Consumed UTF-8 payload string if present, otherwise None.
    """
    replies = await pool.execute_pipeline(
        commands=(
            (RedisRespCommandEnum.MULTI,),
            (RedisRespCommandEnum.GET, secret_key),
            (RedisRespCommandEnum.DEL, secret_key),
            (RedisRespCommandEnum.EXEC,),
        ),
        timeout_seconds=None,
    )
    exec_reply = replies[3] if len(replies) >= 4 else None
    if isinstance(exec_reply, list) and exec_reply and isinstance(exec_reply[0], str):
        return exec_reply[0]
    return None


async def _consume_once_from_pool(
    *,
    pool: RedisConnectionPool,
    secret_key: str,
) -> str | None:
    """Atomically read and delete one ephemeral secret via GETDEL with MULTI/GET/DEL fallback.

    Args:
        pool: Bounded RedisConnectionPool.
        secret_key: Namespaced ephemeral token Redis key.
    Return:
        Consumed UTF-8 secret value if it existed, otherwise None.
    """
    try:
        reply = await pool.execute_command(
            parts=(RedisRespCommandEnum.GETDEL, secret_key),
            timeout_seconds=None,
        )
        result = reply if isinstance(reply, str) else None
        return result
    except RedisRespError as error:
        if "unknown command" in str(error).lower():
            return await _consume_via_multi_get_del(pool=pool, secret_key=secret_key)
        raise


async def _evaluate_rate_limit_window(
    *,
    pool: RedisConnectionPool,
    window_key: str,
    limit: int,
    window_seconds: int,
) -> RedisRateLimitDecision:
    """Atomically increment one rate-limit counter and ensure its TTL without extending windows.

    Args:
        pool: Bounded RedisConnectionPool.
        window_key: Namespaced Redis counter key for this subject/window.
        limit: Positive maximum permitted requests per window.
        window_seconds: Positive window duration in seconds.
    Return:
        RedisRateLimitDecision tuple ``(allowed, current_count, retry_after_seconds)``.
    """
    try:
        replies = await pool.execute_pipeline(
            commands=(
                (RedisRespCommandEnum.INCR, window_key),
                (
                    RedisRespCommandEnum.EXPIRE,
                    window_key,
                    str(window_seconds),
                    RedisSetOptionEnum.NX,
                ),
                (RedisRespCommandEnum.TTL, window_key),
            ),
            timeout_seconds=None,
        )
    except RedisRespError, OSError, TimeoutError:
        _LOGGER.warning("Redis rate-limit check failed open for key %s", window_key)
        return RedisRateLimitDecision(allowed=True, current_count=0, retry_after_seconds=0)

    raw_count = replies[0] if len(replies) >= 1 else None
    raw_ttl = replies[2] if len(replies) >= 3 else None
    current_count = raw_count if isinstance(raw_count, int) else 0
    allowed = current_count <= limit
    remaining_ttl = raw_ttl if isinstance(raw_ttl, int) and raw_ttl > 0 else window_seconds
    retry_after = 0 if allowed else remaining_ttl
    decision = RedisRateLimitDecision(
        allowed=allowed,
        current_count=current_count,
        retry_after_seconds=retry_after,
    )
    return decision


class RedisCoordinationStore:
    """Atomic Redis primitives for single-use ephemeral secrets and bounded rate-limit windows."""

    def __init__(self, *, pool: RedisConnectionPool) -> None:
        """Bind a lifespan-managed RedisConnectionPool to this coordination store.

        Args:
            pool: Application-scoped RedisConnectionPool instance.
        Return:
            None.
        """
        self.pool = pool

    async def store_ephemeral_secret(
        self,
        *,
        key: str,
        value: str,
        ttl_seconds: int,
    ) -> bool:
        """Store a single-use secret with a positive EX TTL, raising when Redis is unavailable.

        Args:
            key: Non-empty logical token identifier.
            value: UTF-8 secret or serialized token state.
            ttl_seconds: Strictly positive expiry duration in seconds.
        Return:
            True when Redis stored the secret, otherwise False.
        """
        validated_ttl = require_positive_int(value=ttl_seconds, label="ttl_seconds")
        secret_key = _format_segment_key(
            pool=self.pool,
            segment=RedisKeyPrefixEnum.EPHEMERAL_SEGMENT,
            key=key,
        )
        result = await _store_secret_in_pool(
            pool=self.pool,
            secret_key=secret_key,
            value=value,
            ttl_seconds=validated_ttl,
        )
        return result

    async def consume_once_getdel(
        self,
        *,
        key: str,
    ) -> str | None:
        """Atomically fetch and delete a single-use secret via GETDEL, raising when Redis is unavailable.

        Args:
            key: Non-empty logical token identifier matching ``store_ephemeral_secret``.
        Return:
            Stored UTF-8 payload on first consumption, or None if already consumed or absent.
        """
        secret_key = _format_segment_key(
            pool=self.pool,
            segment=RedisKeyPrefixEnum.EPHEMERAL_SEGMENT,
            key=key,
        )
        result = await _consume_once_from_pool(
            pool=self.pool,
            secret_key=secret_key,
        )
        return result

    async def check_rate_limit(
        self,
        *,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> RedisRateLimitDecision:
        """Evaluate and increment a fixed-window rate-limit counter atomically, admitting when Redis is down.

        Args:
            key: Non-empty logical rate-limit subject key.
            limit: Strictly positive maximum requests allowed per window.
            window_seconds: Strictly positive fixed-window duration in seconds.
        Return:
            RedisRateLimitDecision ``(allowed, current_count, retry_after_seconds)``.
        """
        validated_limit = require_positive_int(value=limit, label="limit")
        validated_window = require_positive_int(value=window_seconds, label="window_seconds")
        window_key = _format_segment_key(
            pool=self.pool,
            segment=RedisKeyPrefixEnum.RATE_LIMIT_SEGMENT,
            key=key,
        )
        decision = await _evaluate_rate_limit_window(
            pool=self.pool,
            window_key=window_key,
            limit=validated_limit,
            window_seconds=validated_window,
        )
        return decision
