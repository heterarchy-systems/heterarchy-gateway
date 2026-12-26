"""Relay OrchestrationRealtimeEvent using cursor, last_delivered_sequence, resync_required, and Last-Event-ID."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import override
from uuid import UUID

import anyio
import httpx
from fastapi import status
from pydantic import ValidationError

from app.orchestration.application.inner_dto.realtime_inner_dto import (
    OrchestrationRealtimeEventDto,
    RealtimeCommentFrameDto,
    RealtimeEventFrameDto,
    RealtimeQueuedFrameDto,
    RealtimeResyncFrameDto,
    RealtimeSseFrameDto,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.exceptions.realtime_exceptions import (
    OrchestrationRealtimeAdmissionError,
)
from app.orchestration.realtime.realtime_frame_parser import (
    RealtimeSseFrameParser,
    encode_realtime_sse_frame,
    parse_event_cursor,
)
from app.shared.api_calling_box.orchestration_event_calling import (
    OrchestrationEventCalling,
)
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.orchestration.realtime_enums import (
    RealtimeAdmissionErrorByteLimitEnum,
    RealtimeContentEncodingEnum,
    RealtimeEventDispositionEnum,
    RealtimeFrameByteLimitEnum,
    RealtimeHeaderNameEnum,
    RealtimeMediaTypeEnum,
    RealtimeQueueByteCapacityEnum,
    RealtimeQueueEventCapacityEnum,
    RealtimeSendTimeoutMsEnum,
    RealtimeSourceChunkByteLimitEnum,
    RealtimeSseFrameKindEnum,
)
from app.shared.sse.sse_streaming import DeadlineStreamingResponse
from app.shared.types.http_types import SseAsgiSend, is_http_error_status
from app.shared.types.json_contract import decode_json

REALTIME_SEND_TIMEOUT_MS = RealtimeSendTimeoutMsEnum.TIMEOUT_MS


async def _cancel_and_join_task(
    task: asyncio.Task[None] | None,
) -> asyncio.CancelledError | None:
    """Cancel and unconditionally join the request-owned upstream reader task.

    Args:
        task: Source reader task owned by the realtime relay.
    Return:
        First external ``asyncio.CancelledError`` observed while joining, or None.
    """
    if task is None:
        return None
    if not task.done():
        task.cancel()
    pending_cancel: asyncio.CancelledError | None = None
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
    return pending_cancel


async def _close_event_calling(
    *,
    calling: OrchestrationEventCalling,
) -> asyncio.CancelledError | None:
    """Close the request-owned OrchestrationEventCalling resilient to disconnect/re-cancel.

    Args:
        calling: Upstream event caller owning response and HTTP client resources.
    Return:
        First external ``asyncio.CancelledError`` observed while closing, or None.
    """
    pending_cancel: asyncio.CancelledError | None = None
    close_task: asyncio.Task[None] = asyncio.create_task(calling.aclose())
    with anyio.CancelScope(shield=True):
        while not close_task.done():
            try:
                await asyncio.wait({close_task})
            except asyncio.CancelledError as cancel_error:
                if pending_cancel is None:
                    pending_cancel = cancel_error
    if not close_task.cancelled():
        task_error = close_task.exception()
        if task_error is not None:
            raise task_error
    return pending_cancel


class SendTimeoutStreamingResponse(DeadlineStreamingResponse):
    """Apply a bounded deadline to every ASGI response send."""

    def __init__(self, relay: RealtimeStreamRelay) -> None:
        """Bind the response body to its relay resource owner.

        Args:
            relay: Request-scoped producer, queue, and source response owner.
        Return:
            None.
        """
        self._relay = relay
        super().__init__(
            body=relay.stream(),
            send_timeout_seconds=REALTIME_SEND_TIMEOUT_MS / 1000,
            on_close=relay.aclose,
        )

    @override
    async def stream_response(self, send: SseAsgiSend) -> None:
        """Send headers and every body frame under the configured deadline.

        Args:
            send: ASGI send callable owned by Starlette.
        Return:
            None.
        """
        self._send_timeout_seconds = REALTIME_SEND_TIMEOUT_MS / 1000
        await super().stream_response(send=send)


class RealtimeStreamRelay:
    """Own bounded source ordering, producer work, and downstream watermarks."""

    def __init__(
        self,
        calling: OrchestrationEventCalling,
        response: httpx.Response,
        workspace_id: UUID,
        resume_cursor: tuple[int, int] | None,
    ) -> None:
        """Bind the source response and its workspace and resume fences.

        Args:
            calling: Caller responsible for closing the upstream client.
            response: Successful identity-encoded upstream stream.
            workspace_id: Workspace whose observations are allowed downstream.
            resume_cursor: Parsed epoch and sequence supplied in Last-Event-ID.
        Return:
            None.
        """
        self._calling = calling
        self._response = response
        self._workspace_id = workspace_id
        self._resume_cursor = resume_cursor
        self._source_epoch = resume_cursor[0] if resume_cursor is not None else None
        self._last_source_sequence = 0
        self._last_source_cursor: str | None = None
        self._last_source_event: OrchestrationRealtimeEventDto | None = None
        self._last_delivered_sequence = 0
        self._queue: asyncio.Queue[RealtimeQueuedFrameDto] = asyncio.Queue(maxsize=64)
        if self._queue.maxsize != RealtimeQueueEventCapacityEnum.MAX_EVENTS:
            raise RuntimeError("Realtime event queue capacity no longer matches its contract")
        if (
            RealtimeQueueEventCapacityEnum.MAX_EVENTS * RealtimeFrameByteLimitEnum.MAX_BYTES
            != RealtimeQueueByteCapacityEnum.MAX_BYTES
        ):
            raise RuntimeError("Realtime event frame bounds exceed the queue byte budget")
        self._pump_task: asyncio.Task[None] | None = None
        self._failure: Exception | None = None
        self._pump_joined = False
        self._calling_closed = False

    @staticmethod
    def _end_frame() -> RealtimeQueuedFrameDto:
        """Create the internal end marker for a completed source pump.

        Args:
            None.
        Return:
            Empty bounded-queue control frame.
        """
        result = RealtimeQueuedFrameDto(
            kind=RealtimeSseFrameKindEnum.END,
            cursor=None,
            sequence=None,
            last_delivered_sequence=None,
            payload=b"",
        )
        return result

    def _queue_frame(self, frame: RealtimeSseFrameDto) -> RealtimeQueuedFrameDto:
        """Encode a validated frame and retain its source watermark metadata.

        Args:
            frame: Parsed source event, resync, or comment frame.
        Return:
            One bounded queue DTO retaining the exact wire payload.
        """
        payload = encode_realtime_sse_frame(frame=frame)
        match frame:
            case RealtimeEventFrameDto():
                result = RealtimeQueuedFrameDto(
                    kind=RealtimeSseFrameKindEnum.EVENT,
                    cursor=frame.cursor,
                    sequence=frame.sequence,
                    last_delivered_sequence=None,
                    payload=payload,
                )
            case RealtimeResyncFrameDto():
                result = RealtimeQueuedFrameDto(
                    kind=RealtimeSseFrameKindEnum.RESYNC,
                    cursor=None,
                    sequence=None,
                    last_delivered_sequence=frame.resync.last_delivered_sequence,
                    payload=payload,
                )
            case RealtimeCommentFrameDto():
                result = RealtimeQueuedFrameDto(
                    kind=RealtimeSseFrameKindEnum.COMMENT,
                    cursor=None,
                    sequence=None,
                    last_delivered_sequence=None,
                    payload=payload,
                )
        return result

    def _observe_epoch(self, epoch: int) -> None:
        """Bind the source epoch on first frame and enforce it thereafter.

        Args:
            epoch: Epoch from one validated event or resync notice.
        Return:
            None.
        """
        if self._source_epoch is None:
            self._source_epoch = epoch
        elif self._source_epoch != epoch:
            raise ValueError("Realtime source changed hub epoch inside one stream")

    def _require_workspace_event(self, event: OrchestrationRealtimeEventDto) -> None:
        """Require the source workspace filter to match every event.

        Args:
            event: Validated source event.
        Return:
            None.
        """
        if event.workspace_id != self._workspace_id:
            raise ValueError("Realtime source event escaped the requested Workspace")

    def _classify_event(
        self,
        cursor: str,
        event: OrchestrationRealtimeEventDto,
    ) -> RealtimeEventDispositionEnum:
        """Classify duplicates, resume-fenced frames, and new source events.

        Args:
            cursor: Canonical source epoch and sequence cursor.
            event: Validated source event data.
        Return:
            One event-order decision for the relay.
        """
        same_event = (
            event.sequence == self._last_source_sequence
            and cursor == self._last_source_cursor
            and event == self._last_source_event
        )
        behind_resume = self._resume_cursor is not None and event.sequence <= self._resume_cursor[1]
        moved_backwards = (
            self._last_source_cursor is not None
            and event.sequence <= self._last_source_sequence
            and not same_event
        )
        match (same_event, behind_resume, moved_backwards):
            case (True, _, _):
                result = RealtimeEventDispositionEnum.DUPLICATE
            case (False, _, True):
                raise ValueError("Realtime source event sequence moved backwards")
            case (False, True, False):
                result = RealtimeEventDispositionEnum.RESUME_FENCED
            case _:
                result = RealtimeEventDispositionEnum.NEW
        return result

    def _remember_source_event(self, cursor: str, event: OrchestrationRealtimeEventDto) -> None:
        """Advance source-side ordering after a previously unseen cursor.

        Args:
            cursor: Canonical source event cursor.
            event: Source event data bound to that cursor.
        Return:
            None.
        """
        self._last_source_sequence = event.sequence
        self._last_source_cursor = cursor
        self._last_source_event = event

    def _accept_source_event(self, frame: RealtimeEventFrameDto) -> bool:
        """Filter exact replays and validate monotonic scoped source events.

        Args:
            frame: Parsed source event frame.
        Return:
            Whether this frame should enter the downstream queue.
        """
        cursor = frame.cursor
        event = frame.event
        self._require_workspace_event(event=event)
        self._observe_epoch(epoch=event.epoch)
        disposition = self._classify_event(cursor=cursor, event=event)
        match disposition:
            case RealtimeEventDispositionEnum.DUPLICATE:
                result = False
            case RealtimeEventDispositionEnum.RESUME_FENCED:
                self._remember_source_event(cursor=cursor, event=event)
                result = False
            case RealtimeEventDispositionEnum.NEW:
                self._remember_source_event(cursor=cursor, event=event)
                result = True
        return result

    def _verify_resync_watermark(self, frame: RealtimeResyncFrameDto) -> None:
        """Match a terminal source notice to all source events already received.

        Args:
            frame: Terminal resync frame after prior queued events were sent.
        Return:
            None when source epoch and source delivery watermark agree.
        """
        self._observe_epoch(epoch=frame.resync.current_epoch)
        if frame.resync.last_delivered_sequence != self._last_source_sequence:
            raise ValueError("Realtime resync watermark does not match source event order")

    def _accept_source_frame(self, frame: RealtimeSseFrameDto) -> bool:
        """Validate source event order and retain terminal resync frames.

        Args:
            frame: Parsed event, resync, or comment frame.
        Return:
            Whether the frame is part of the source stream.
        """
        match frame:
            case RealtimeEventFrameDto():
                result = self._accept_source_event(frame=frame)
            case RealtimeResyncFrameDto():
                self._verify_resync_watermark(frame=frame)
                result = True
            case RealtimeCommentFrameDto():
                result = True
        return result

    def _record_downstream_delivery(self, frame: RealtimeQueuedFrameDto) -> None:
        """Advance the client watermark only after ASGI send has completed.

        Args:
            frame: Encoded source event frame whose send completed.
        Return:
            None.
        """
        if frame.kind is RealtimeSseFrameKindEnum.EVENT:
            if frame.sequence is None:
                raise ValueError("Realtime queued event is missing its sequence")
            self._last_delivered_sequence = frame.sequence

    def _raise_pump_failure(self) -> None:
        """Propagate a source pump failure after its queued prefix is sent.

        Args:
            None.
        Return:
            None when the pump ended normally.
        """
        if self._failure is not None:
            raise self._failure

    async def _pump_source(self) -> None:
        """Read source chunks and backpressure into the bounded frame queue.

        Args:
            None.
        Return:
            None.
        """

        parser = RealtimeSseFrameParser()
        try:
            async for transport_chunk in self._response.aiter_raw():
                chunk_size = RealtimeSourceChunkByteLimitEnum.MAX_BYTES
                for offset in range(0, len(transport_chunk), chunk_size):
                    chunk = transport_chunk[offset : offset + chunk_size]
                    for frame in parser.feed(chunk=chunk):
                        if not self._accept_source_frame(frame=frame):
                            continue
                        queued = self._queue_frame(frame=frame)
                        await self._queue.put(queued)
                        if isinstance(frame, RealtimeResyncFrameDto):
                            await self._queue.put(self._end_frame())
                            return
            for frame in parser.finish():
                queued = self._queue_frame(frame=frame)
                await self._queue.put(queued)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self._failure = error
        await self._queue.put(self._end_frame())

    async def _join_pump_if_needed(self) -> asyncio.CancelledError | None:
        """Cancel and join the upstream pump task once, tracking completion.

        Args:
            None.
        Return:
            Observed external ``asyncio.CancelledError``, or None.
        """
        if self._pump_joined:
            return None
        cancel_error = await _cancel_and_join_task(task=self._pump_task)
        self._pump_joined = True
        return cancel_error

    async def _close_calling_if_needed(self) -> asyncio.CancelledError | None:
        """Close the upstream event caller once, tracking completion.

        Args:
            None.
        Return:
            Observed external ``asyncio.CancelledError``, or None.
        """
        if self._calling_closed:
            return None
        cancel_error = await _close_event_calling(calling=self._calling)
        self._calling_closed = True
        return cancel_error

    async def aclose(self) -> None:
        """Cancel and join the producer before closing the source response.

        Args:
            None.
        Return:
            None.
        """
        pump_cancel: asyncio.CancelledError | None = None
        calling_cancel: asyncio.CancelledError | None = None
        try:
            pump_cancel = await self._join_pump_if_needed()
        finally:
            calling_cancel = await self._close_calling_if_needed()
        pending_cancel = pump_cancel if pump_cancel is not None else calling_cancel
        if pending_cancel is not None:
            raise pending_cancel

    async def stream(self) -> AsyncGenerator[bytes]:
        """Relay frames and own producer completion on every cancellation path.

        Args:
            None.
        Return:
            Incremental SSE frames for StreamingResponse.
        """
        self._pump_task = asyncio.create_task(
            self._pump_source(),
            name="orchestration-realtime-source-pump",
        )
        try:
            while True:
                frame = await self._queue.get()
                if frame.kind is RealtimeSseFrameKindEnum.END:
                    self._raise_pump_failure()
                    break
                yield frame.payload
                self._record_downstream_delivery(frame=frame)
        finally:
            await self.aclose()


def _require_identity_encoding(response: httpx.Response, workspace_id: UUID) -> None:
    """Reject compressed streams before their body reader starts.

    Args:
        response: Open upstream response.
        workspace_id: Workspace used to correlate the Gateway failure.
    Return:
        None for the supported identity encoding.
    """
    encoding = (
        response.headers.get(
            RealtimeHeaderNameEnum.CONTENT_ENCODING.value,
            RealtimeContentEncodingEnum.IDENTITY.value,
        )
        .strip()
        .lower()
    )
    if encoding != RealtimeContentEncodingEnum.IDENTITY.value:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_unsupported_content_encoding",
            message="Upstream orchestration event stream used unsupported content encoding",
            retryable=False,
            workspace_id=workspace_id,
        )


async def _source_admission_error(
    response: httpx.Response,
    workspace_id: UUID,
) -> OrchestrationRealtimeAdmissionError:
    """Read and preserve one bounded typed source admission error.

    Args:
        response: Non-200 upstream subscription response.
        workspace_id: Workspace selected by the Gateway route.
    Return:
        Typed source status and body with optional retry guidance.
    """
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=RealtimeSourceChunkByteLimitEnum.MAX_BYTES):
        if len(body) + len(chunk) > RealtimeAdmissionErrorByteLimitEnum.MAX_BYTES:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="orchestration_realtime_error_too_large",
                message="Upstream orchestration realtime error exceeded its byte limit",
                retryable=False,
                workspace_id=workspace_id,
            )
        body.extend(chunk)
    error = OrchestrationBackendErrorResponse.model_validate(decode_json(payload=bytes(body)))
    error_dto = error.to_inner_dto()
    retry_after = response.headers.get(RealtimeHeaderNameEnum.RETRY_AFTER.value)
    result = OrchestrationRealtimeAdmissionError(
        status_code=response.status_code,
        error=error_dto,
        retry_after=retry_after,
    )
    return result


async def open_realtime_stream(
    calling: OrchestrationEventCalling,
    workspace_id: UUID,
    last_event_id: str | None,
    session_id: str | None,
) -> SendTimeoutStreamingResponse:
    """Open and validate a source SSE response before returning HTTP headers.

    Args:
        calling: Request-owned Orchestration event caller.
        workspace_id: Workspace scope selected by the Gateway route.
        last_event_id: Optional source cursor supplied by the caller.
        session_id: Optional source session-read selector.
    Return:
        Managed streaming response whose owner closes every upstream resource.
    """
    try:
        response = await calling.open_events(
            workspace_id=workspace_id, last_event_id=last_event_id, session_id=session_id
        )
        _require_identity_encoding(response=response, workspace_id=workspace_id)
        if is_http_error_status(status_code=response.status_code):
            raise await _source_admission_error(response=response, workspace_id=workspace_id)
        if response.status_code != status.HTTP_200_OK:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="orchestration_invalid_event_stream_status",
                message="Upstream orchestration returned an unexpected event-stream status",
                retryable=False,
                workspace_id=workspace_id,
            )
        content_type = (
            response.headers.get(RealtimeHeaderNameEnum.CONTENT_TYPE.value, "")
            .split(";", 1)[0]
            .strip()
            .lower()
        )
        if content_type != RealtimeMediaTypeEnum.EVENT_STREAM.value:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="orchestration_invalid_event_stream",
                message="Upstream orchestration did not return an event stream",
                retryable=False,
                workspace_id=workspace_id,
            )
        resume_cursor = (
            parse_event_cursor(value=last_event_id) if last_event_id is not None else None
        )
    except httpx.TimeoutException as error:
        await calling.aclose()
        raise OrchestrationExcept(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="orchestration_timeout",
            message="Upstream orchestration event stream timed out before admission",
            retryable=True,
            workspace_id=workspace_id,
        ) from error
    except httpx.HTTPError as error:
        await calling.aclose()
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_transport_error",
            message="Upstream orchestration event stream transport failed",
            retryable=True,
            workspace_id=workspace_id,
        ) from error
    except (ValidationError, ValueError) as error:
        await calling.aclose()
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_event_stream_error",
            message="Upstream orchestration returned an invalid event-stream admission error",
            retryable=False,
            workspace_id=workspace_id,
        ) from error
    except BaseException:
        await calling.aclose()
        raise
    relay = RealtimeStreamRelay(
        calling=calling, response=response, workspace_id=workspace_id, resume_cursor=resume_cursor
    )
    result = SendTimeoutStreamingResponse(relay=relay)
    return result
