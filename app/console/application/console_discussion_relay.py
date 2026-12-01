"""Pass-through SSE relay forwarding Orchestration Discussion Arena events."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

import anyio
import httpx
from fastapi import status
from pydantic import ValidationError

from app.console.application.console_discussion_app import validate_discussion_session_segment
from app.console.schema.discussion.console_discussion_handoff_schema import (
    PlanDiscussionHandoffRequest,
)
from app.console.utils.chat_stream_utils import UpstreamSseBuffer
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionStreamEventEnum,
)
from app.shared.ingredient_element.gateway.sse_enums import SseHeaderNameEnum, SseMediaTypeEnum
from app.shared.sse.sse_streaming import (
    SSE_KEEPALIVE_BYTES,
    DeadlineStreamingResponse,
    encode_sse_frame,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_error_status
from app.shared.types.json_contract import decode_json

_LOGGER = logging.getLogger(__name__)
_MAX_ADMISSION_ERROR_BYTES = 65_536
_CLOSE_CLEANUP_BUDGET_SECONDS = 0.5


async def _read_upstream_admission_error(*, response: httpx.Response) -> OrchestrationExcept:
    """Read a bounded upstream rejection payload and translate it to OrchestrationExcept.

    Args:
        response: Non-200 streaming response returned before SSE admission.
    Return:
        Structured OrchestrationExcept preserving status, code, message, and retryable flag.
    """
    raw = await response.aread()
    snippet = raw[:_MAX_ADMISSION_ERROR_BYTES]
    code = "ORCHESTRATION_STREAM_REJECTED"
    message = f"Orchestration rejected discussion stream with HTTP {response.status_code}"
    retryable = False
    try:
        parsed = as_json_object(value=decode_json(payload=snippet))
    except ValidationError, ValueError:
        parsed = None
    if parsed is not None:
        code = optional_non_empty_str(value=parsed.get("code")) or code
        message = optional_non_empty_str(value=parsed.get("message")) or message
        raw_retryable = parsed.get("retryable")
        if isinstance(raw_retryable, bool):
            retryable = raw_retryable
    result = OrchestrationExcept(
        status_code=response.status_code,
        code=code,
        message=message,
        retryable=retryable,
    )
    return result


def _require_event_stream_content_type(*, response: httpx.Response) -> None:
    """Require an upstream text/event-stream content type before forwarding SSE.

    Args:
        response: Opened HTTP 200 upstream response.
    Return:
        None when the content type matches text/event-stream.
    """
    raw_content_type = response.headers.get(SseHeaderNameEnum.CONTENT_TYPE.value, "")
    media_type = raw_content_type.split(";", 1)[0].strip().lower()
    if media_type != SseMediaTypeEnum.EVENT_STREAM.value:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_INVALID_EVENT_STREAM",
            message="Upstream Orchestration did not return a text/event-stream response",
            retryable=False,
        )


async def _invoke_done_trigger(*, on_done: Callable[[], Awaitable[None]] | None) -> None:
    """Invoke the authoritative completion sync trigger safely without disrupting SSE delivery.

    Args:
        on_done: Optional async callback verifying durable Orchestration completion records.
    Return:
        None.
    """
    if on_done is None:
        return
    try:
        await on_done()
    except Exception:
        _LOGGER.debug("Discussion SSE done notification sync callback failed cleanly")


async def _run_owned_discussion_close(
    *,
    coro: Coroutine[None, None, None],
    step_label: str,
) -> tuple[bool, asyncio.CancelledError | None]:
    """Run one discussion close step in an owned joined task resilient to disconnect/re-cancel.

    Args:
        coro: Async close coroutine for either upstream response or event caller.
        step_label: Fixed diagnostic label logged when close fails.
    Return:
        Tuple ``(closed_ok, pending_cancel_or_None)``. ``closed_ok`` is True only when
        ``coro`` completed without error or cancellation.
    """
    deadline = time.monotonic() + _CLOSE_CLEANUP_BUDGET_SECONDS
    pending_cancel: asyncio.CancelledError | None = None
    inner_cancel: asyncio.CancelledError | None = None
    timed_out = False

    async def _guarded() -> None:
        nonlocal inner_cancel
        try:
            await coro
        except asyncio.CancelledError as err:
            inner_cancel = err
            raise

    task = asyncio.create_task(_guarded())
    try:
        with anyio.CancelScope(shield=True):
            while not task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    timed_out = True
                    break
                try:
                    await asyncio.wait({task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not task.done():
            task.cancel()
            with anyio.CancelScope(shield=True):
                while not task.done():
                    try:
                        await asyncio.wait({task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if task.cancelled():
        if pending_cancel is None and not timed_out and inner_cancel is not None:
            pending_cancel = inner_cancel
        return (False, pending_cancel)

    task_error = task.exception()
    if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
        raise task_error
    if isinstance(task_error, Exception):
        _LOGGER.warning(
            "discussion_stream_close_failed step=%s error_type=%s",
            step_label,
            type(task_error).__name__,
        )
        return (False, pending_cancel)
    return (True, pending_cancel)


class _DiscussionStreamCleanup:
    """Coordinate idempotent two-path reclamation across ``on_close`` and generator ``finally``.

    Each underlying resource (upstream ``response`` and request-scoped ``calling``) is
    marked closed only after its close coroutine actually succeeds. If the first cleanup
    path (``on_close``) fails or is cancelled, the second cleanup path (generator
    ``finally``) still reclaims every resource not yet confirmed closed.
    """

    __slots__ = ("_calling", "_calling_closed", "_response", "_response_closed")

    def __init__(
        self,
        *,
        calling: OrchestrationEventCalling,
        response: httpx.Response | None,
    ) -> None:
        """Bind upstream response and caller for two-phase resource reclamation.

        Args:
            calling: Request-scoped OrchestrationEventCalling instance.
            response: Open upstream streaming httpx.Response, or None before open.
        Return:
            None.
        """
        self._calling = calling
        self._response = response
        self._response_closed = response is None
        self._calling_closed = False

    async def _close_response_if_needed(self) -> asyncio.CancelledError | None:
        """Close upstream streaming response when not yet confirmed closed.

        ``httpx.Response.aclose()`` flips ``response.is_closed = True`` before awaiting
        ``response.stream.aclose()``. If the first close fails or is cancelled, retrying
        ``response.aclose()`` would become a no-op; on retry we therefore close the
        underlying ``AsyncByteStream`` directly so the second cleanup actually reclaims it.

        Args:
            None.
        Return:
            Observed ``asyncio.CancelledError`` to re-propagate, or None.
        """
        if self._response_closed or self._response is None:
            return None
        close_coro = (
            self._response.stream.aclose()
            if self._response.is_closed and isinstance(self._response.stream, httpx.AsyncByteStream)
            else self._response.aclose()
        )
        closed_ok, pending_cancel = await _run_owned_discussion_close(
            coro=close_coro,
            step_label="discussion_response_aclose",
        )
        if closed_ok:
            self._response_closed = True
        return pending_cancel

    async def _close_calling_if_needed(self) -> asyncio.CancelledError | None:
        """Close OrchestrationEventCalling when not yet confirmed closed.

        Args:
            None.
        Return:
            Observed ``asyncio.CancelledError`` to re-propagate, or None.
        """
        if self._calling_closed:
            return None
        closed_ok, pending_cancel = await _run_owned_discussion_close(
            coro=self._calling.aclose(),
            step_label="discussion_calling_aclose",
        )
        if closed_ok:
            self._calling_closed = True
        return pending_cancel

    async def close_all(self) -> None:
        """Reclaim all unclosed discussion stream resources in isolated steps.

        Args:
            None.
        Return:
            None.
        """
        response_cancel = await self._close_response_if_needed()
        calling_cancel = await self._close_calling_if_needed()
        pending_cancel = response_cancel if response_cancel is not None else calling_cancel
        if pending_cancel is not None:
            raise pending_cancel


async def _relay_discussion_frames(
    *,
    cleanup: _DiscussionStreamCleanup,
    response: httpx.Response,
    on_done: Callable[[], Awaitable[None]] | None = None,
) -> AsyncIterator[bytes]:
    """Incrementally decode and re-encode upstream Orchestration SSE frames.

    Args:
        cleanup: Dual-path cleanup coordinator reclaiming response and caller on exit.
        response: Open streaming httpx.Response carrying text/event-stream.
        on_done: Optional callback triggered solely by ``done`` to verify durable completion state.
    Return:
        Async iterator emitting bounded UTF-8 SSE frames and keepalives.
    """
    parser = UpstreamSseBuffer()
    done_triggered = False
    try:
        async for line in response.aiter_lines():
            is_keepalive, frame = parser.feed_line(line=line)
            if is_keepalive:
                yield SSE_KEEPALIVE_BYTES
                continue
            if frame is not None:
                if not done_triggered and frame.event_name == DiscussionStreamEventEnum.DONE.value:
                    done_triggered = True
                    await _invoke_done_trigger(on_done=on_done)
                yield encode_sse_frame(
                    event=frame.event_name,
                    data=frame.data,
                    max_frame_bytes=int(DiscussionBudgetEnum.SSE_MAX_FRAME_BYTES),
                )
        trailing = parser.flush_pending()
        if trailing is not None:
            if not done_triggered and trailing.event_name == DiscussionStreamEventEnum.DONE.value:
                done_triggered = True
                await _invoke_done_trigger(on_done=on_done)
            yield encode_sse_frame(
                event=trailing.event_name,
                data=trailing.data,
                max_frame_bytes=int(DiscussionBudgetEnum.SSE_MAX_FRAME_BYTES),
            )
    finally:
        await cleanup.close_all()


async def _open_validated_discussion_sse_response(
    *,
    calling: OrchestrationEventCalling,
    open_stream: Callable[[], Awaitable[httpx.Response]],
    stream_label: str,
    on_done: Callable[[], Awaitable[None]] | None = None,
) -> DeadlineStreamingResponse:
    """Open, admit, and wrap one upstream Discussion SSE stream into DeadlineStreamingResponse.

    Args:
        calling: Request-scoped Orchestration event stream caller.
        open_stream: Zero-argument async opener returning the raw upstream httpx.Response.
        stream_label: Human-readable stream name used in timeout/transport error messages.
        on_done: Optional async trigger invoked on upstream ``done`` frames.
    Return:
        DeadlineStreamingResponse streaming validated frames until completion or disconnect.
    """
    response: httpx.Response | None = None
    try:
        response = await open_stream()
        if is_http_error_status(status_code=response.status_code):
            raise await _read_upstream_admission_error(response=response)
        if response.status_code != status.HTTP_200_OK:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="ORCHESTRATION_UNEXPECTED_STREAM_STATUS",
                message=f"Upstream Orchestration returned an unexpected {stream_label} status",
                retryable=False,
            )
        _require_event_stream_content_type(response=response)
    except httpx.TimeoutException as error:
        await _DiscussionStreamCleanup(calling=calling, response=response).close_all()
        raise OrchestrationExcept(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="ORCHESTRATION_TIMEOUT",
            message=f"Upstream Orchestration {stream_label} timed out before admission",
            retryable=True,
        ) from error
    except httpx.HTTPError as error:
        await _DiscussionStreamCleanup(calling=calling, response=response).close_all()
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_UNAVAILABLE",
            message=f"Upstream Orchestration {stream_label} transport failed",
            retryable=True,
        ) from error
    except BaseException as error:
        try:
            await _DiscussionStreamCleanup(calling=calling, response=response).close_all()
        except asyncio.CancelledError:
            if isinstance(error, asyncio.CancelledError):
                raise error from None
            raise
        raise

    cleanup = _DiscussionStreamCleanup(calling=calling, response=response)
    result = DeadlineStreamingResponse(
        body=_relay_discussion_frames(
            cleanup=cleanup,
            response=response,
            on_done=on_done,
        ),
        send_timeout_seconds=float(DiscussionBudgetEnum.SSE_SEND_TIMEOUT_SECONDS),
        on_close=cleanup.close_all,
    )
    return result


async def open_discussion_stream_response(
    *,
    calling: OrchestrationEventCalling,
    session_id: str,
    on_done: Callable[[], Awaitable[None]] | None = None,
) -> DeadlineStreamingResponse:
    """Open and validate an Orchestration discussion SSE stream before returning headers.

    Args:
        calling: Request-scoped Orchestration event stream caller.
        session_id: Target Discussion session identifier.
        on_done: Optional async trigger fired on ``done`` to verify authoritative completions.
    Return:
        DeadlineStreamingResponse streaming validated frames until completion or disconnect.
    """
    segment = validate_discussion_session_segment(session_id=session_id)
    result = await _open_validated_discussion_sse_response(
        calling=calling,
        open_stream=lambda: calling.open_discussion_stream(session_id=segment),
        stream_label="discussion stream",
        on_done=on_done,
    )
    return result


async def open_discussion_plan_handoff_stream_response(
    *,
    calling: OrchestrationEventCalling,
    session_id: str,
    request: PlanDiscussionHandoffRequest,
) -> DeadlineStreamingResponse:
    """Open and validate a Moderator live planning SSE stream before returning headers.

    Args:
        calling: Request-scoped Orchestration event stream caller.
        session_id: Target Discussion session identifier.
        request: Validated optional additional instructions for plan synthesis.
    Return:
        DeadlineStreamingResponse streaming live planning progress and final plan handoff.
    """
    segment = validate_discussion_session_segment(session_id=session_id)
    body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    result = await _open_validated_discussion_sse_response(
        calling=calling,
        open_stream=lambda: calling.open_discussion_plan_handoff_stream(
            session_id=segment,
            body=body,
        ),
        stream_label="discussion plan-handoff stream",
    )
    return result
