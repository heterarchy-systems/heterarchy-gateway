"""Wall-clock and monotonic epoch millisecond utilities for the Console module."""

import time
from collections.abc import Sequence


def now_epoch_ms() -> int:
    """Return the current wall-clock time in epoch milliseconds.

    Args:
        None.
    Return:
        Epoch milliseconds.
    """
    result = int(time.time() * 1000)
    return result


def next_monotonic_epoch_ms(*, base_ms: int, existing_timestamps: Sequence[int]) -> int:
    """Return a timestamp strictly greater than any existing record in the same scope.

    Args:
        base_ms: Wall-clock epoch milliseconds.
        existing_timestamps: Existing record creation/open timestamps.
    Return:
        Monotonic epoch milliseconds preserving creation order inside sub-millisecond bursts.
    """
    result = (
        max(base_ms, *(ts + 1 for ts in existing_timestamps)) if existing_timestamps else base_ms
    )
    return result
