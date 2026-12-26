"""Join request-owned tasks without leaking them when the owner is cancelled."""

import asyncio
import time

import anyio


async def join_owned_task[ResultT](
    *,
    task: asyncio.Task[ResultT],
    timeout_seconds: float | None,
) -> tuple[bool, asyncio.CancelledError | None]:
    """Wait for an owned task to finish, deferring cancellation of the caller.

    A task still running at the deadline is cancelled and then joined without a further
    bound, so it never outlives its owner. Ordinary failures stay on the task for the caller
    to read; a fatal ``BaseException`` is raised here.

    Args:
        task: Task created and exclusively owned by the caller.
        timeout_seconds: Wait budget before the task is cancelled, or None to wait for it.
    Return:
        Whether the deadline cancelled the task, and the first caller cancellation to re-raise.
    """
    deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
    pending_cancel: asyncio.CancelledError | None = None
    timed_out = False
    with anyio.CancelScope(shield=True):
        while not task.done():
            remaining = None
            if deadline is not None and not timed_out:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    timed_out = True
                    remaining = None
                    task.cancel()
            try:
                await asyncio.wait({task}, timeout=remaining)
            except asyncio.CancelledError as cancel_error:
                pending_cancel = pending_cancel or cancel_error
    if not task.cancelled():
        error = task.exception()
        if error is not None and not isinstance(error, Exception):
            raise error
    result = (timed_out, pending_cancel)
    return result
