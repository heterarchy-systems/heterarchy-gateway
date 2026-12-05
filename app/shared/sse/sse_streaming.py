"""Shared SSE framing, header builders, and deadline-enforcing StreamingResponse."""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import Final, override

import anyio
import httpx
from fastapi import status
from fastapi.responses import StreamingResponse

from app.shared.ingredient_element.gateway.sse_enums import (
    SseHeaderNameEnum,
    SseHeaderValueEnum,
    SseMediaTypeEnum,
)
from app.shared.types.http_types import SseAsgiMessage, SseAsgiSend

SSE_KEEPALIVE_BYTES: Final[bytes] = b": keepalive\n\n"


def build_sse_response_headers() -> httpx.Headers:
    """Build standard unbuffered non-cached HTTP response headers for SSE streams.

    Args:
        None.
    Return:
        Headers setting ``Cache-Control: no-cache`` and ``X-Accel-Buffering: no``.
    """
    result = httpx.Headers(
        (
            (
                SseHeaderNameEnum.CACHE_CONTROL.value,
                SseHeaderValueEnum.NO_CACHE.value,
            ),
            (
                SseHeaderNameEnum.X_ACCEL_BUFFERING.value,
                SseHeaderValueEnum.PROXY_BUFFERING_DISABLED.value,
            ),
        )
    )
    return result


def _validate_sse_header_token(*, value: str, label: str) -> str:
    """Require a non-empty single-line SSE token without control characters.

    Args:
        value: Candidate SSE event name or event id string.
        label: Field label included in validation errors.
    Return:
        Validated single-line SSE token.
    """
    if not value or any(char in value for char in ("\r", "\n", "\x00")):
        raise ValueError(f"SSE {label} must be a non-empty single-line string")
    result = value
    return result


def _validate_sse_frame_args(
    *,
    event: str,
    event_id: str | None,
    retry_ms: int | None,
) -> None:
    """Validate SSE frame metadata fields before encoding.

    Args:
        event: SSE event name.
        event_id: Optional SSE event cursor identifier.
        retry_ms: Optional non-negative client retry delay in milliseconds.
    Return:
        None when all metadata fields satisfy SSE framing constraints.
    """
    _validate_sse_header_token(value=event, label="event")
    if event_id is not None:
        _validate_sse_header_token(value=event_id, label="event_id")
    if retry_ms is not None and retry_ms < 0:
        raise ValueError("SSE retry_ms must be non-negative")


def _build_sse_frame_lines(
    *,
    event: str,
    data: str,
    event_id: str | None,
    retry_ms: int | None,
) -> list[str]:
    """Assemble ordered SSE field lines without trailing blank line.

    Args:
        event: Validated SSE event name.
        data: Event data text (single-line or multi-line).
        event_id: Optional validated SSE event identifier.
        retry_ms: Optional validated retry interval in milliseconds.
    Return:
        Ordered SSE lines ready for UTF-8 encoding.
    """
    lines = [f"event: {event}"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    if retry_ms is not None:
        lines.append(f"retry: {retry_ms}")
    normalized_data = data.replace("\r\n", "\n").replace("\r", "\n")
    lines.extend(f"data: {line}" for line in normalized_data.split("\n"))
    result = lines
    return result


def encode_sse_frame(
    *,
    event: str,
    data: str,
    event_id: str | None = None,
    retry_ms: int | None = None,
    max_frame_bytes: int | None = None,
) -> bytes:
    """Encode one SSE event frame terminated by a blank line.

    Args:
        event: Non-empty single-line SSE event name.
        data: Event data payload string.
        event_id: Optional single-line SSE event id.
        retry_ms: Optional non-negative SSE retry delay in milliseconds.
        max_frame_bytes: Optional maximum encoded UTF-8 byte length for the frame.
    Return:
        UTF-8 encoded SSE frame bytes terminated by ``\\n\\n``.
    """
    _validate_sse_frame_args(event=event, event_id=event_id, retry_ms=retry_ms)
    lines = _build_sse_frame_lines(
        event=event,
        data=data,
        event_id=event_id,
        retry_ms=retry_ms,
    )
    encoded = ("\n".join(lines) + "\n\n").encode("utf-8")
    if max_frame_bytes is not None and len(encoded) > max_frame_bytes:
        raise ValueError("Encoded SSE frame exceeded max_frame_bytes")
    result = encoded
    return result


class DeadlineStreamingResponse(StreamingResponse):
    """StreamingResponse enforcing a per-frame send deadline and deterministic close hook."""

    def __init__(
        self,
        body: AsyncIterator[bytes],
        *,
        send_timeout_seconds: float,
        on_close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Bind the response stream body, per-frame send deadline, and cleanup callback.

        Args:
            body: Async iterator yielding encoded SSE byte frames.
            send_timeout_seconds: Maximum duration allowed per downstream ASGI send.
            on_close: Optional async cleanup hook executed in ``finally``.
        Return:
            None.
        """
        self._body = body
        self._send_timeout_seconds = send_timeout_seconds
        self._on_close = on_close
        super().__init__(
            body,
            status_code=status.HTTP_200_OK,
            headers=build_sse_response_headers(),
            media_type=SseMediaTypeEnum.EVENT_STREAM.value,
        )

    @override
    async def stream_response(self, send: SseAsgiSend) -> None:
        """Send response headers and every SSE frame under the configured send deadline.

        Args:
            send: ASGI send callable owned by Starlette.
        Return:
            None.
        """

        async def send_with_deadline(message: SseAsgiMessage) -> None:
            """Bound one downstream ASGI send frame against stalled consumers.

            Args:
                message: ASGI response payload frame from StreamingResponse.
            Return:
                None.
            """
            await asyncio.wait_for(send(message), timeout=self._send_timeout_seconds)

        try:
            await super().stream_response(send=send_with_deadline)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    if self._on_close is not None:
                        await self._on_close()
                finally:
                    if isinstance(self._body, AsyncGenerator):
                        await self._body.aclose()
