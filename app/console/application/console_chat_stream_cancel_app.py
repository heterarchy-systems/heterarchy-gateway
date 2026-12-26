"""Stream close, remote Runner cancel classification, and resource cleanup helpers."""

import asyncio
import logging
from collections.abc import Coroutine

import httpx
from fastapi import status

from app.console.utils.runner_proxy_utils import parse_runner_error_envelope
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
from app.shared.sse.owned_task import join_owned_task
from app.shared.types.http_types import read_response_prefix
from app.shared.types.json_contract import decode_json
from app.shared.types.upstream_exchange import UpstreamJsonExchange

_LOGGER = logging.getLogger(__name__)
_CHAT_CLEANUP_GRACE_SECONDS = float(ConsoleChatBudgetEnum.CHAT_CLEANUP_GRACE_MS) / 1000.0
_RUNNER_ERROR_BODY_MAX_BYTES = 8192
_VALID_CLI_PROVIDERS: tuple[str, ...] = tuple(member.value for member in ConsoleCliProviderEnum)


async def _run_owned_close_step(
    *,
    coro: Coroutine[None, None, None],
    timeout_seconds: float,
    step_label: str,
) -> asyncio.CancelledError | None:
    """Run one close step in an owned task, logging a failure instead of raising it.

    Args:
        coro: Close coroutine to run.
        timeout_seconds: Wait budget before the close task is cancelled.
        step_label: Fixed diagnostic label logged when close fails.
    Return:
        First caller ``asyncio.CancelledError`` observed while joining, or None.
    """
    task = asyncio.create_task(coro)
    _, pending_cancel = await join_owned_task(task=task, timeout_seconds=timeout_seconds)
    task_error = None if task.cancelled() else task.exception()
    if task_error is not None:
        _LOGGER.warning(
            "chat_stream_cleanup_step_failed step=%s error_type=%s",
            step_label,
            type(task_error).__name__,
        )
    return pending_cancel


async def read_and_close_runner_rejection(
    *,
    response: httpx.Response,
) -> tuple[str | None, str | None]:
    """Decode the error envelope of a rejected Runner stream and close the response.

    Args:
        response: Open non-2xx Runner streaming response.
    Return:
        Runner error code and message, each None when the body does not carry it.
    """
    envelope: tuple[str | None, str | None] = (None, None)
    try:
        body = await read_response_prefix(
            response=response,
            max_bytes=_RUNNER_ERROR_BODY_MAX_BYTES,
        )
        if body:
            envelope = parse_runner_error_envelope(payload=decode_json(payload=body))
    except httpx.HTTPError, ValueError:
        _LOGGER.debug("Runner stream rejection carried no readable error envelope")
    pending_cancel = await _run_owned_close_step(
        coro=response.aclose(),
        timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        step_label="non_2xx_response_aclose",
    )
    if pending_cancel is not None:
        raise pending_cancel
    return envelope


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
    )
    return result


def _log_cancel_receipt(*, receipt: RunnerCancelReceipt) -> None:
    """Emit structured metadata logs for Runner cancel outcomes without sensitive payloads.

    Args:
        receipt: Classified RunnerCancelReceipt for the aborted chat run.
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
) -> asyncio.CancelledError | None:
    """Deliver ``POST /v1/runs/{run_id}/cancel`` within the grace budget and join the task.

    Args:
        runner_calling: Pooled Runner JSON caller.
        run_id: Target Runner run identifier to signal cancellation for.
        grace_seconds: Remote cancel delivery budget in seconds.
    Return:
        First caller cancellation observed, if any.
    """
    cancel_task: asyncio.Task[UpstreamJsonExchange] = asyncio.create_task(
        runner_calling.cancel_run(run_id=run_id, timeout_seconds=grace_seconds)
    )
    _, pending_cancel = await join_owned_task(task=cancel_task, timeout_seconds=grace_seconds)
    if cancel_task.cancelled():
        receipt = RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="timeout",
            http_status=None,
            run_id=run_id,
        )
    else:
        task_error = cancel_task.exception()
        if isinstance(task_error, Exception):
            receipt = _classify_cancel_exception(run_id=run_id, error=task_error)
        else:
            receipt = decode_runner_cancel_exchange(
                expected_run_id=run_id,
                exchange=cancel_task.result(),
            )
    _log_cancel_receipt(receipt=receipt)
    return pending_cancel


async def _cleanup_stream_resources(
    *,
    response: httpx.Response | None,
    runner_stream_calling: RunnerStreamCalling,
    runner_calling: RunnerCalling,
    run_id: str,
    reached_final: bool,
) -> None:
    """Close response, stream caller, and signal remote cancel in three isolated steps.

    Every step runs even when an earlier one fails or the caller is cancelled again; the first
    cancellation is re-raised once all steps finish.

    Args:
        response: Open upstream streaming httpx.Response, or None if aborted before open.
        runner_stream_calling: Pooled Runner SSE stream caller.
        runner_calling: Pooled Runner JSON caller used for POST /v1/runs/{run_id}/cancel.
        run_id: Active Runner run identifier.
        reached_final: Whether the stream ended cleanly without requiring remote cancel.
    """
    pending_cancel: asyncio.CancelledError | None = None

    if response is not None:
        step1_cancel = await _run_owned_close_step(
            coro=response.aclose(),
            timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
            step_label="response_aclose",
        )
        if pending_cancel is None:
            pending_cancel = step1_cancel

    step2_cancel = await _run_owned_close_step(
        coro=runner_stream_calling.aclose(),
        timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        step_label="runner_stream_calling_aclose",
    )
    if pending_cancel is None:
        pending_cancel = step2_cancel

    if not reached_final:
        step3_cancel = await _deliver_remote_cancel(
            runner_calling=runner_calling,
            run_id=run_id,
            grace_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        )
        if pending_cancel is None:
            pending_cancel = step3_cancel

    if pending_cancel is not None:
        raise pending_cancel
