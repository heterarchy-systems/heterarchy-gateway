"""High-level typed Redis cache store with mandatory TTLs and single-flight coalescing."""

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Sequence

import anyio

from app.shared.ingredient_element.gateway.redis_cache_enums import (
    RedisKeyPrefixEnum,
    RedisPoolBudgetEnum,
    RedisRespCommandEnum,
    RedisSetOptionEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import RedisRespError, bounded_close_timeout

_LOGGER = logging.getLogger(__name__)


def _require_positive_int(*, value: int, label: str) -> int:
    """Validate that an integer TTL or budget parameter is strictly positive.

    Args:
        value: Integer parameter to validate.
        label: Parameter name included in ValueError messages.
    Return:
        The validated positive integer value.
    """
    if value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _require_non_negative_int(*, value: int, label: str) -> int:
    """Validate that an integer wait budget parameter is non-negative.

    Args:
        value: Integer parameter to validate.
        label: Parameter name included in ValueError messages.
    Return:
        The validated non-negative integer value.
    """
    if value < 0:
        raise ValueError(f"{label} must be >= 0")
    return value


async def _read_str_from_pool(
    *,
    pool: RedisConnectionPool,
    formatted_key: str,
    fail_open: bool,
) -> str | None:
    """Read one string value from Redis with optional fail-open transport handling.

    Args:
        pool: Bounded RedisConnectionPool.
        formatted_key: Pre-validated, namespace-prefixed Redis key.
        fail_open: When True, return None on transport errors or disabled pool.
    Return:
        Stored UTF-8 string value, or None on miss or fail-open unavailability.
    """
    if not pool.config.enabled and fail_open:
        return None
    try:
        reply = await pool.execute_command(
            parts=(RedisRespCommandEnum.GET, formatted_key),
        )
    except RedisRespError, OSError, TimeoutError:
        if fail_open:
            _LOGGER.debug("Redis cache read failed open for key %s", formatted_key)
            return None
        raise
    result = reply if isinstance(reply, str) else None
    return result


async def _write_str_to_pool(
    *,
    pool: RedisConnectionPool,
    formatted_key: str,
    value: str,
    ttl_seconds: int,
    fail_open: bool,
) -> bool:
    """Write one string value with a mandatory positive EX TTL.

    Args:
        pool: Bounded RedisConnectionPool.
        formatted_key: Pre-validated, namespace-prefixed Redis key.
        value: UTF-8 string payload to store.
        ttl_seconds: Validated positive TTL in seconds.
        fail_open: When True, return False on transport errors or disabled pool.
    Return:
        True when Redis acknowledged OK, otherwise False.
    """
    if not pool.config.enabled and fail_open:
        return False
    try:
        reply = await pool.execute_command(
            parts=(
                RedisRespCommandEnum.SET,
                formatted_key,
                value,
                RedisSetOptionEnum.EX,
                str(ttl_seconds),
            ),
        )
    except RedisRespError, OSError, TimeoutError:
        if fail_open:
            _LOGGER.debug("Redis cache write failed open for key %s", formatted_key)
            return False
        raise
    result = reply == "OK"
    return result


async def _delete_keys_from_pool(
    *,
    pool: RedisConnectionPool,
    formatted_keys: tuple[str, ...],
    fail_open: bool,
) -> int:
    """Delete one or more formatted keys from Redis via DEL.

    Args:
        pool: Bounded RedisConnectionPool.
        formatted_keys: Tuple of pre-validated, namespace-prefixed Redis keys.
        fail_open: When True, return 0 on transport errors or disabled pool.
    Return:
        Integer count of keys deleted by Redis.
    """
    if not formatted_keys:
        return 0
    if not pool.config.enabled and fail_open:
        return 0
    try:
        reply = await pool.execute_command(
            parts=(RedisRespCommandEnum.DEL, *formatted_keys),
        )
    except RedisRespError, OSError, TimeoutError:
        if fail_open:
            _LOGGER.debug("Redis cache delete failed open for %d keys", len(formatted_keys))
            return 0
        raise
    result = reply if isinstance(reply, int) else 0
    return result


async def _release_owned_singleflight_lock(
    *,
    pool: RedisConnectionPool,
    lock_key: str,
    owner_token: str,
) -> None:
    """Atomically release a single-flight lock only if ``owner_token`` still matches via WATCH/MULTI.

    Args:
        pool: Bounded RedisConnectionPool.
        lock_key: Fully qualified single-flight lock key.
        owner_token: Cryptographic token minted by the lock acquirer.
    Return:
        None.
    """
    release_timeout = bounded_close_timeout(
        timeout_seconds=pool.config.command_timeout_seconds,
    )
    with anyio.CancelScope(shield=True):
        try:
            async with pool.checkout_session(timeout_seconds=release_timeout) as session:
                await session.execute_command(parts=(RedisRespCommandEnum.WATCH, lock_key))
                observed = await session.execute_command(parts=(RedisRespCommandEnum.GET, lock_key))
                if observed == owner_token:
                    await session.execute_pipeline(
                        commands=(
                            (RedisRespCommandEnum.MULTI,),
                            (RedisRespCommandEnum.DEL, lock_key),
                            (RedisRespCommandEnum.EXEC,),
                        )
                    )
                else:
                    await session.execute_command(parts=(RedisRespCommandEnum.UNWATCH,))
        except RedisRespError, OSError, TimeoutError:
            _LOGGER.debug("Single-flight lock release skipped after transient Redis error")


async def _poll_singleflight_follower(
    *,
    pool: RedisConnectionPool,
    formatted_key: str,
    lock_key: str,
    poll_interval_ms: int,
    wait_budget_ms: int,
) -> str | None:
    """Poll Redis in bounded intervals while another leader populates ``formatted_key``.

    Args:
        pool: Bounded RedisConnectionPool.
        formatted_key: Target cache key being populated by the leader.
        lock_key: Corresponding single-flight lock key.
        poll_interval_ms: Positive polling sleep interval in milliseconds.
        wait_budget_ms: Non-negative maximum wait budget in milliseconds.
    Return:
        Cached string if the leader populated the key in time, else None to trigger fallback.
    """
    if wait_budget_ms <= 0:
        return None
    poll_interval_seconds = float(poll_interval_ms) / 1000.0
    deadline = time.monotonic() + (float(wait_budget_ms) / 1000.0)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return None
        await asyncio.sleep(min(poll_interval_seconds, remaining))
        try:
            replies = await pool.execute_pipeline(
                commands=(
                    (RedisRespCommandEnum.GET, formatted_key),
                    (RedisRespCommandEnum.GET, lock_key),
                ),
            )
        except RedisRespError, OSError, TimeoutError:
            _LOGGER.debug("Single-flight follower poll failed open for key %s", formatted_key)
            return None
        cached_value = replies[0] if len(replies) >= 1 else None
        if isinstance(cached_value, str):
            return cached_value
        active_lock = replies[1] if len(replies) >= 2 else None
        if active_lock is None:
            return None


async def _run_singleflight(
    *,
    pool: RedisConnectionPool,
    formatted_key: str,
    ttl_seconds: int,
    compute: Callable[[], Awaitable[str]],
    should_cache: Callable[[str], bool] | None,
    lock_ttl_ms: int,
    poll_interval_ms: int,
    wait_budget_ms: int,
) -> str:
    """Coordinate cache lookup, single-flight leadership, follower polling, and fail-open fallback.

    Args:
        pool: Bounded RedisConnectionPool.
        formatted_key: Pre-validated, namespace-prefixed Redis key.
        ttl_seconds: Validated positive TTL in seconds for cached results.
        compute: Async producer invoked on cache miss or fallback.
        should_cache: Optional predicate deciding whether the computed payload may be cached.
        lock_ttl_ms: Positive distributed lock lease duration in milliseconds.
        poll_interval_ms: Positive follower poll interval in milliseconds.
        wait_budget_ms: Non-negative follower wait budget in milliseconds.
    Return:
        Cached or freshly computed UTF-8 payload string.
    """
    if not pool.config.enabled:
        return await compute()

    try:
        cached = await pool.execute_command(parts=(RedisRespCommandEnum.GET, formatted_key))
    except RedisRespError, OSError, TimeoutError:
        _LOGGER.debug("Single-flight initial read failed open for key %s", formatted_key)
        return await compute()
    if isinstance(cached, str):
        return cached

    lock_key = f"{formatted_key}{RedisKeyPrefixEnum.SINGLEFLIGHT_LOCK_SUFFIX}"
    owner_token = secrets.token_hex(int(RedisPoolBudgetEnum.LOCK_TOKEN_BYTES))
    try:
        lock_reply = await pool.execute_command(
            parts=(
                RedisRespCommandEnum.SET,
                lock_key,
                owner_token,
                RedisSetOptionEnum.NX,
                RedisSetOptionEnum.PX,
                str(lock_ttl_ms),
            ),
        )
    except RedisRespError, OSError, TimeoutError:
        _LOGGER.debug("Single-flight lock acquire failed open for key %s", formatted_key)
        return await compute()

    if lock_reply == "OK":
        try:
            fresh_value = await compute()
            allow_cache = True if should_cache is None else should_cache(fresh_value)
            if allow_cache:
                await _write_str_to_pool(
                    pool=pool,
                    formatted_key=formatted_key,
                    value=fresh_value,
                    ttl_seconds=ttl_seconds,
                    fail_open=True,
                )
            return fresh_value
        finally:
            await _release_owned_singleflight_lock(
                pool=pool,
                lock_key=lock_key,
                owner_token=owner_token,
            )

    coalesced = await _poll_singleflight_follower(
        pool=pool,
        formatted_key=formatted_key,
        lock_key=lock_key,
        poll_interval_ms=poll_interval_ms,
        wait_budget_ms=wait_budget_ms,
    )
    if coalesced is not None:
        return coalesced
    return await compute()


class RedisCacheStore:
    """High-level typed Redis cache primitive with mandatory TTLs and single-flight coalescing."""

    def __init__(self, *, pool: RedisConnectionPool) -> None:
        """Bind a lifespan-managed RedisConnectionPool to this cache store.

        Args:
            pool: Application-scoped RedisConnectionPool instance.
        Return:
            None.
        """
        self.pool = pool

    async def read_str(
        self,
        *,
        key: str,
        fail_open: bool = True,
    ) -> str | None:
        """Read one UTF-8 string value from Redis under the pool key prefix.

        Args:
            key: Non-empty logical cache key.
            fail_open: When True, return None if Redis is disabled or unreachable.
        Return:
            Stored string value, or None on miss or fail-open unavailability.
        """
        formatted_key = self.pool.format_key(key=key)
        result = await _read_str_from_pool(
            pool=self.pool,
            formatted_key=formatted_key,
            fail_open=fail_open,
        )
        return result

    async def write_str(
        self,
        *,
        key: str,
        value: str,
        ttl_seconds: int,
        fail_open: bool = True,
    ) -> bool:
        """Write one UTF-8 string value with a mandatory positive EX TTL.

        Rejects ``ttl_seconds <= 0`` with ValueError so no immortal key can pin memory under
        Redis ``volatile-ttl`` eviction.

        Args:
            key: Non-empty logical cache key.
            value: UTF-8 string payload to store.
            ttl_seconds: Strictly positive TTL in seconds.
            fail_open: When True, return False if Redis is disabled or unreachable.
        Return:
            True when Redis acknowledged the write, otherwise False.
        """
        validated_ttl = _require_positive_int(value=ttl_seconds, label="ttl_seconds")
        formatted_key = self.pool.format_key(key=key)
        result = await _write_str_to_pool(
            pool=self.pool,
            formatted_key=formatted_key,
            value=value,
            ttl_seconds=validated_ttl,
            fail_open=fail_open,
        )
        return result

    async def delete_keys(
        self,
        *,
        keys: Sequence[str],
        fail_open: bool = True,
    ) -> int:
        """Delete one or more logical cache keys under the pool namespace via DEL.

        Args:
            keys: Sequence of non-empty logical cache keys to remove.
            fail_open: When True, return 0 if Redis is disabled or unreachable.
        Return:
            Count of keys removed by Redis.
        """
        formatted_keys = tuple(self.pool.format_key(key=entry) for entry in keys)
        result = await _delete_keys_from_pool(
            pool=self.pool,
            formatted_keys=formatted_keys,
            fail_open=fail_open,
        )
        return result

    async def fetch_or_compute_singleflight(
        self,
        *,
        key: str,
        ttl_seconds: int,
        compute: Callable[[], Awaitable[str]],
        should_cache: Callable[[str], bool] | None = None,
        lock_ttl_ms: int = int(RedisPoolBudgetEnum.DEFAULT_SINGLEFLIGHT_LOCK_TTL_MS),
        poll_interval_ms: int = int(RedisPoolBudgetEnum.DEFAULT_SINGLEFLIGHT_POLL_INTERVAL_MS),
        wait_budget_ms: int = int(RedisPoolBudgetEnum.DEFAULT_SINGLEFLIGHT_WAIT_BUDGET_MS),
    ) -> str:
        """Read a cached value or coalesce concurrent recomputation under a distributed Redis lock.

        Args:
            key: Non-empty logical cache key.
            ttl_seconds: Strictly positive TTL in seconds for cached payloads.
            compute: Async callable producing the fresh UTF-8 string on miss.
            should_cache: Optional predicate permitting caching of the freshly computed value.
            lock_ttl_ms: Positive single-flight lock TTL in milliseconds.
            poll_interval_ms: Positive follower poll interval in milliseconds (~75ms default).
            wait_budget_ms: Non-negative follower wait budget in milliseconds before direct compute.
        Return:
            Cached, coalesced, or freshly computed UTF-8 payload string.
        """
        validated_ttl = _require_positive_int(value=ttl_seconds, label="ttl_seconds")
        validated_lock_ttl = _require_positive_int(value=lock_ttl_ms, label="lock_ttl_ms")
        validated_poll_ms = _require_positive_int(
            value=poll_interval_ms,
            label="poll_interval_ms",
        )
        validated_wait_ms = _require_non_negative_int(
            value=wait_budget_ms,
            label="wait_budget_ms",
        )
        formatted_key = self.pool.format_key(key=key)
        result = await _run_singleflight(
            pool=self.pool,
            formatted_key=formatted_key,
            ttl_seconds=validated_ttl,
            compute=compute,
            should_cache=should_cache,
            lock_ttl_ms=validated_lock_ttl,
            poll_interval_ms=validated_poll_ms,
            wait_budget_ms=validated_wait_ms,
        )
        return result
