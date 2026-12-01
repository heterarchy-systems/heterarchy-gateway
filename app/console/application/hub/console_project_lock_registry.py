"""Application-scoped canonical identity lock registry for Console project mutations and provisioning."""

import asyncio
import os
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from app.console.exceptions.console_exceptions import console_conflict_error

DEFAULT_PROJECT_LOCK_MAX_RETRIES = 6
DEFAULT_PROJECT_LOCK_WAIT_TIMEOUT_SECONDS = 15.0
_ID_KEY_PREFIX = "id:"
_PATH_KEY_PREFIX = "path:"


class _LockSlot:
    """Reference-counted asyncio lock slot stored inside KeyedProjectLockRegistry."""

    __slots__ = ("lock", "waiters")

    def __init__(self) -> None:
        """Initialize an unlocked slot with zero active waiters.

        Args:
            None.
        Return:
            None.
        """
        self.lock = asyncio.Lock()
        self.waiters = 0


def canonical_id_lock_key(*, identifier: str) -> str:
    """Build the canonical lock key for a project_id or adopted workspace_id.

    Args:
        identifier: Non-blank project or workspace identifier string.
    Return:
        Canonical globally orderable lock key with ``id:`` prefix.
    """
    cleaned = identifier.strip()
    result = f"{_ID_KEY_PREFIX}{cleaned}" if cleaned else ""
    return result


def canonical_path_lock_keys(*, host_path: str) -> tuple[str, ...]:
    """Derive canonical normalized path reservation lock keys for a local project path.

    Symlinks are not dereferenced so symlinked draft rows remain distinct from their
    targets while redundant separators, trailing slashes, and parent segments collapse
    into the same serialization boundary. Non-symlink existing directories also include
    their resolved real path (handling macOS ``/var`` -> ``/private/var`` aliases).

    Args:
        host_path: Raw or normalized absolute filesystem path.
    Return:
        Sorted deduplicated tuple of ``path:`` lock keys.
    """
    raw = host_path.strip()
    if not raw:
        empty: tuple[str, ...] = ()
        return empty
    normalized = os.path.normpath(raw)
    trimmed = normalized.rstrip("/\\")
    base_key = trimmed if trimmed else normalized[:1]
    keys: set[str] = {f"{_PATH_KEY_PREFIX}{base_key}"}
    candidate = Path(base_key)
    try:
        if candidate.is_absolute() and not candidate.is_symlink() and candidate.exists():
            resolved = str(candidate.resolve(strict=True))
            keys.add(f"{_PATH_KEY_PREFIX}{resolved}")
    except OSError:
        pass
    result = tuple(sorted(keys))
    return result


def canonical_ordered_lock_keys(*, keys: Sequence[str]) -> tuple[str, ...]:
    """Deduplicate and globally sort lock keys to enforce deadlock-free acquisition order.

    Args:
        keys: Unordered sequence of candidate lock keys.
    Return:
        Sorted tuple of unique non-empty lock keys.
    """
    result = tuple(sorted({key for key in keys if key}))
    return result


def _claim_lock_slots(
    *,
    state_lock: threading.Lock,
    slots: dict[str, _LockSlot],
    ordered_keys: tuple[str, ...],
) -> tuple[tuple[str, _LockSlot], ...]:
    """Reserve refcounted lock slots for an ordered key sequence."""
    claimed: list[tuple[str, _LockSlot]] = []
    with state_lock:
        for key in ordered_keys:
            slot = slots.get(key)
            if slot is None:
                slot = _LockSlot()
                slots[key] = slot
            slot.waiters += 1
            claimed.append((key, slot))
    result = tuple(claimed)
    return result


def _release_lock_slots(
    *,
    state_lock: threading.Lock,
    slots: dict[str, _LockSlot],
    claimed: tuple[tuple[str, _LockSlot], ...],
    acquired: list[_LockSlot],
) -> None:
    """Release acquired asyncio locks in reverse order and prune zero-waiter slots."""
    for slot in reversed(acquired):
        slot.lock.release()
    with state_lock:
        for key, slot in claimed:
            slot.waiters -= 1
            if slot.waiters <= 0 and not slot.lock.locked() and slots.get(key) is slot:
                del slots[key]


async def _acquire_slots_bounded(
    *,
    claimed: tuple[tuple[str, _LockSlot], ...],
    acquired: list[_LockSlot],
    timeout_seconds: float,
) -> None:
    """Acquire every slot in global sorted order within the remaining wait budget."""
    if timeout_seconds <= 0.0:
        raise console_conflict_error("Project lock acquisition timed out; retry the request")
    try:
        async with asyncio.timeout(timeout_seconds):
            for _key, slot in claimed:
                await slot.lock.acquire()
                acquired.append(slot)
    except TimeoutError as error:
        raise console_conflict_error(
            "Project lock acquisition timed out while another operation was in progress"
        ) from error


class KeyedProjectLockRegistry:
    """Scope.APP canonical lock registry serializing Console project and workspace mutations."""

    def __init__(
        self,
        *,
        default_max_retries: int = DEFAULT_PROJECT_LOCK_MAX_RETRIES,
        default_timeout_seconds: float = DEFAULT_PROJECT_LOCK_WAIT_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize the empty free-threading-safe keyed lock registry.

        Args:
            default_max_retries: Maximum lock re-acquisition attempts when canonical IDs drift.
            default_timeout_seconds: Total wait budget for acquiring canonical locks.
        Return:
            None.
        """
        self._state_lock = threading.Lock()
        self._slots: dict[str, _LockSlot] = {}
        self._default_max_retries = default_max_retries
        self._default_timeout_seconds = default_timeout_seconds

    def active_key_count(self) -> int:
        """Return the number of currently tracked lock keys for diagnostics and tests.

        Args:
            None.
        Return:
            Count of live lock entries in the registry.
        """
        with self._state_lock:
            count = len(self._slots)
        return count

    @asynccontextmanager
    async def acquire_ordered(
        self,
        *,
        keys: Sequence[str],
        timeout_seconds: float | None = None,
    ) -> AsyncGenerator[tuple[str, ...]]:
        """Acquire locks for ``keys`` in global sorted order within a bounded timeout.

        Args:
            keys: Candidate lock keys to deduplicate and sort.
            timeout_seconds: Optional wait budget override in seconds.
        Return:
            Async context manager yielding the sorted tuple of held lock keys.
        """
        ordered_keys = canonical_ordered_lock_keys(keys=keys)
        budget = self._default_timeout_seconds if timeout_seconds is None else timeout_seconds
        claimed = _claim_lock_slots(
            state_lock=self._state_lock,
            slots=self._slots,
            ordered_keys=ordered_keys,
        )
        acquired: list[_LockSlot] = []
        try:
            await _acquire_slots_bounded(
                claimed=claimed,
                acquired=acquired,
                timeout_seconds=budget,
            )
            yield ordered_keys
        finally:
            _release_lock_slots(
                state_lock=self._state_lock,
                slots=self._slots,
                claimed=claimed,
                acquired=acquired,
            )

    @asynccontextmanager
    async def acquire_stable(
        self,
        *,
        resolve_keys: Callable[[], Awaitable[Sequence[str]]],
        max_retries: int | None = None,
        timeout_seconds: float | None = None,
    ) -> AsyncGenerator[tuple[str, ...]]:
        """Acquire locks in global sorted order and verify identity stability after acquisition.

        If re-querying ``resolve_keys`` under the held locks reveals that the canonical
        project_id, normalized path, or adopted workspace alias set changed while waiting,
        all held locks are released and re-acquired in global sorted order up to the
        configured retry and deadline caps.

        Args:
            resolve_keys: Async callback computing the current canonical lock keys from DB.
            max_retries: Optional cap on re-acquisition retries when the key set changes.
            timeout_seconds: Optional total wait deadline in seconds across all retries.
        Return:
            Async context manager yielding the verified stable sorted tuple of held lock keys.
        """
        retry_cap = self._default_max_retries if max_retries is None else max_retries
        budget = self._default_timeout_seconds if timeout_seconds is None else timeout_seconds
        deadline = time.monotonic() + budget
        claimed, acquired, stable_keys = await _acquire_verified_stable_slots(
            state_lock=self._state_lock,
            slots=self._slots,
            resolve_keys=resolve_keys,
            retry_cap=retry_cap,
            deadline=deadline,
        )
        try:
            yield stable_keys
        finally:
            _release_lock_slots(
                state_lock=self._state_lock,
                slots=self._slots,
                claimed=claimed,
                acquired=acquired,
            )


async def _acquire_verified_stable_slots(
    *,
    state_lock: threading.Lock,
    slots: dict[str, _LockSlot],
    resolve_keys: Callable[[], Awaitable[Sequence[str]]],
    retry_cap: int,
    deadline: float,
) -> tuple[tuple[tuple[str, _LockSlot], ...], list[_LockSlot], tuple[str, ...]]:
    """Acquire and re-verify canonical lock slots until stable or retry/deadline caps trip."""
    for _attempt in range(max(0, retry_cap) + 1):
        candidate_keys = canonical_ordered_lock_keys(keys=await resolve_keys())
        remaining = deadline - time.monotonic()
        claimed = _claim_lock_slots(
            state_lock=state_lock,
            slots=slots,
            ordered_keys=candidate_keys,
        )
        acquired: list[_LockSlot] = []
        try:
            await _acquire_slots_bounded(
                claimed=claimed,
                acquired=acquired,
                timeout_seconds=remaining,
            )
            verified_keys = canonical_ordered_lock_keys(keys=await resolve_keys())
            if verified_keys == candidate_keys:
                result = (claimed, acquired, verified_keys)
                return result
        except BaseException:
            _release_lock_slots(
                state_lock=state_lock,
                slots=slots,
                claimed=claimed,
                acquired=acquired,
            )
            raise
        _release_lock_slots(
            state_lock=state_lock,
            slots=slots,
            claimed=claimed,
            acquired=acquired,
        )
    raise console_conflict_error(
        "Project canonical identity changed concurrently; lock acquisition retry limit exceeded"
    )
