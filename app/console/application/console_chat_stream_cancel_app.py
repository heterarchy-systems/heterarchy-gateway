"""Stream close, remote Runner cancel classification, and resource cleanup helpers."""

import asyncio
import logging
import time
from collections.abc import Coroutine

import anyio
import httpx
from fastapi import status

from app.shared.api_calling_box.runner_calling import (
    RunnerCalling,
    RunnerCancelReceipt,
    decode_runner_cancel_exchange,
)
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatBudgetEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.runner_enums import RunnerCancelOutcomeEnum
from app.shared.types.upstream_exchange import UpstreamJsonExchange

_LOGGER = logging.getLogger(__name__)
_CHAT_CLEANUP_GRACE_SECONDS = float(ConsoleChatBudgetEnum.CHAT_CLEANUP_GRACE_MS) / 1000.0
_VALID_CLI_PROVIDERS: tuple[str, ...] = tuple(member.value for member in ConsoleCliProviderEnum)


async def _run_owned_close_step(
    *,
    coro: Coroutine[None, None, None],
    timeout_seconds: float,
    step_label: str,
) -> asyncio.CancelledError | None:
    """Execute one isolated close coroutine inside an owned task and join before returning.

    Uses ``anyio.CancelScope(shield=True)`` to avoid repeated Starlette task-group cancel
    interrupts on disconnect AND an explicit re-cancellation capture loop so direct
    ``asyncio.Task.cancel()`` still completes cleanup and re-propagates the original cancel.
    Because the owned task is unconditionally joined before return, this budget does NOT
    guarantee an absolute wall-clock upper bound against a non-cooperative task.

    Args:
        coro: Close coroutine owned and awaited to completion or cancellation.
        timeout_seconds: Delivery/close wait budget before cancelling the owned task.
        step_label: Fixed diagnostic label logged when close fails cleanly.
    Return:
        First external ``asyncio.CancelledError`` observed during wait/join, or None.
    """
    deadline = time.monotonic() + timeout_seconds
    pending_cancel: asyncio.CancelledError | None = None
    task = asyncio.create_task(coro)
    try:
        with anyio.CancelScope(shield=True):
            while not task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                try:
                    await asyncio.wait({task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not task.done():
            task.cancel()
            # Unconditional join guarantees zero leaked request-owned tasks; does not
            # guarantee an absolute wall-clock bound for non-cooperative tasks.
            with anyio.CancelScope(shield=True):
                while not task.done():
                    try:
                        await asyncio.wait({task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if not task.cancelled():
        task_error = task.exception()
        if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
            raise task_error
        if isinstance(task_error, Exception):
            _LOGGER.warning(
                "chat_stream_cleanup_step_failed step=%s error_type=%s",
                step_label,
                type(task_error).__name__,
            )
    return pending_cancel


def _classify_cancel_exception(
    *,
    run_id: str,
    error: Exception,
) -> RunnerCancelReceipt:
    """Map a failed remote cancel call into an unconfirmed RunnerCancelReceipt.

    Args:
        run_id: Target Runner run identifier.
        error: Exception raised by ``RunnerCalling.cancel_run``.
    Return:
        RunnerCancelReceipt with outcome ``cancel_unconfirmed`` and a closed reason tag.
    """
    http_status: int | None = None
    reason = "error"
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        reason = "timeout"
    elif isinstance(error, BaseExcept):
        http_status = error.status_code
        if error.status_code == status.HTTP_504_GATEWAY_TIMEOUT:
            reason = "timeout"
        elif error.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
            reason = "http_5xx"
        else:
            reason = f"http_{error.status_code}"
    elif isinstance(error, (httpx.HTTPError, OSError)):
        reason = "transport_error"
    result = RunnerCancelReceipt(
        outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
        reason=reason,
        http_status=http_status,
        run_id=run_id,
        run_id_matched=False,
        cancelled=None,
    )
    return result


def _log_cancel_receipt(*, receipt: RunnerCancelReceipt) -> None:
    """Emit structured metadata logs for Runner cancel outcomes without sensitive payloads.

    Args:
        receipt: Classified RunnerCancelReceipt for the aborted chat run.
    Return:
        None.
    """
    log_extra = {
        "run_id": receipt.run_id,
        "cancel_outcome": receipt.outcome.value,
        "reason": receipt.reason,
        "http_status": receipt.http_status,
    }
    if receipt.outcome == RunnerCancelOutcomeEnum.CANCEL_SIGNAL_ACCEPTED:
        _LOGGER.info(
            "chat_stream_remote_cancel_signal_accepted run_id=%s outcome=%s status=%s",
            receipt.run_id,
            receipt.outcome.value,
            receipt.http_status,
            extra=log_extra,
        )
        return
    _LOGGER.warning(
        "chat_stream_remote_cancel_unconfirmed run_id=%s outcome=%s reason=%s status=%s",
        receipt.run_id,
        receipt.outcome.value,
        receipt.reason,
        receipt.http_status,
        extra=log_extra,
    )


async def _deliver_remote_cancel(
    *,
    runner_calling: RunnerCalling,
    run_id: str,
    grace_seconds: float,
) -> tuple[RunnerCancelReceipt, asyncio.CancelledError | None]:
    """Deliver ``POST /v1/runs/{run_id}/cancel`` within ``CHAT_CLEANUP_GRACE_MS`` and join.

    ``CHAT_CLEANUP_GRACE_MS`` (500ms) is the remote cancel delivery budget owned by this
    cleanup frame. This frame creates and unconditionally joins the cancel task before
    returning so zero request-owned tasks leak; it does NOT guarantee an absolute
    wall-clock upper bound against a non-cooperative task that ignores cancellation.

    Args:
        runner_calling: Pooled Runner JSON caller.
        run_id: Target Runner run identifier to signal cancellation for.
        grace_seconds: Remote cancel delivery budget in seconds.
    Return:
        Tuple of ``(RunnerCancelReceipt, first_observed_CancelledError_or_None)``.
    """
    deadline = time.monotonic() + grace_seconds
    pending_cancel: asyncio.CancelledError | None = None
    cancel_task: asyncio.Task[UpstreamJsonExchange] = asyncio.create_task(
        runner_calling.cancel_run(run_id=run_id, timeout_seconds=grace_seconds)
    )
    try:
        with anyio.CancelScope(shield=True):
            while not cancel_task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                try:
                    await asyncio.wait({cancel_task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            # Unconditional join guarantees task ownership with zero orphaned cancel tasks;
            # non-cooperative tasks have no absolute wall-clock ceiling.
            with anyio.CancelScope(shield=True):
                while not cancel_task.done():
                    try:
                        await asyncio.wait({cancel_task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if cancel_task.cancelled():
        receipt = RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="timeout",
            http_status=None,
            run_id=run_id,
            run_id_matched=False,
            cancelled=None,
        )
    else:
        task_error = cancel_task.exception()
        if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
            raise task_error
        if isinstance(task_error, Exception):
            receipt = _classify_cancel_exception(run_id=run_id, error=task_error)
        else:
            receipt = decode_runner_cancel_exchange(
                expected_run_id=run_id,
                exchange=cancel_task.result(),
            )
    _log_cancel_receipt(receipt=receipt)
    result = (receipt, pending_cancel)
    return result


async def _cleanup_stream_resources(
    *,
    response: httpx.Response | None,
    runner_stream_calling: RunnerStreamCalling,
    runner_calling: RunnerCalling,
    run_id: str,
    reached_final: bool,
) -> None:
    """Close response, stream caller, and signal remote cancel in three isolated steps.

    Each step runs in an independent exception-isolated owned task and joins before
    returning. Re-cancellation during cleanup is recorded and re-propagated only after
    all cleanup steps finish. ``CHAT_CLEANUP_GRACE_MS=500`` bounds remote cancel delivery
    attempt time, without guaranteeing an absolute ceiling for non-cooperative tasks.

    Args:
        response: Open upstream streaming httpx.Response, or None if aborted before open.
        runner_stream_calling: Pooled Runner SSE stream caller.
        runner_calling: Pooled Runner JSON caller used for POST /v1/runs/{run_id}/cancel.
        run_id: Active Runner run identifier.
        reached_final: Whether the stream ended cleanly without requiring remote cancel.
    Return:
        None.
    """
    pending_cancel: asyncio.CancelledError | None = None

    # Step 1: Close upstream streaming response (isolated).
    if response is not None:
        step1_cancel = await _run_owned_close_step(
            coro=response.aclose(),
            timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
            step_label="response_aclose",
        )
        if pending_cancel is None:
            pending_cancel = step1_cancel

    # Step 2: Close Runner stream caller (isolated).
    step2_cancel = await _run_owned_close_step(
        coro=runner_stream_calling.aclose(),
        timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        step_label="runner_stream_calling_aclose",
    )
    if pending_cancel is None:
        pending_cancel = step2_cancel

    # Step 3: Deliver remote cancel within CHAT_CLEANUP_GRACE_MS=500 budget (isolated).
    if not reached_final:
        _receipt, step3_cancel = await _deliver_remote_cancel(
            runner_calling=runner_calling,
            run_id=run_id,
            grace_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        )
        if pending_cancel is None:
            pending_cancel = step3_cancel

    if pending_cancel is not None:
        raise pending_cancel
