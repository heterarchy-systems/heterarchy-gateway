"""SSE framing and upstream heterarchy-runner SSE line parser utilities."""

from dataclasses import dataclass

from pydantic import ValidationError

from app.console.schema.chat.console_chat_schema import ConsoleChatLiveEvent
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatSseEventEnum
from app.shared.sse.sse_streaming import encode_sse_frame


@dataclass(frozen=True, slots=True, kw_only=True)
class UpstreamSseFrame:
    """One completed upstream SSE event frame or keepalive comment."""

    event_name: str
    data: str


def encode_chat_sse_frame(*, event: ConsoleChatSseEventEnum, payload_json: str) -> bytes:
    """Serialize one console chat SSE frame terminated by a blank line.

    Args:
        event: Closed SSE event name.
        payload_json: Single-line UTF-8 JSON payload.
    Return:
        Encoded UTF-8 SSE frame bytes.
    """
    sanitized = payload_json.replace("\r", " ").replace("\n", " ")
    result = encode_sse_frame(
        event=event.value, data=sanitized, event_id=None, retry_ms=None, max_frame_bytes=None
    )
    return result


def decode_live_event_frame(*, raw_data: str) -> bytes | None:
    """Validate and re-encode one upstream Runner `cli_event` SSE frame.

    Args:
        raw_data: JSON payload carried in upstream `cli_event`.
    Return:
        Encoded Gateway `cli_event` SSE frame bytes, or None when invalid.
    """
    try:
        event = ConsoleChatLiveEvent.model_validate_json(raw_data)
    except ValidationError:
        return None
    result = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.CLI_EVENT,
        payload_json=event.model_dump_json(),
    )
    return result


class UpstreamSseBuffer:
    """Line-by-line SSE parser yielding complete frames from heterarchy-runner /v1/runs/stream."""

    def __init__(self) -> None:
        """Initialize empty event/data accumulators.

        Args:
            None.
        Return:
            None.
        """
        self._event_name: str = ""
        self._data_lines: list[str] = []

    def feed_line(self, *, line: str) -> tuple[bool, UpstreamSseFrame | None]:
        """Consume one SSE line and emit either keepalive signal or a completed frame.

        Args:
            line: One stripped line emitted by httpx.Response.aiter_lines().
        Return:
            Tuple of (is_keepalive_comment, completed_frame_or_None).
        """
        if line == "":
            flushed = (False, self.flush_pending())
            return flushed
        if line.startswith(":"):
            keepalive = (True, None)
            return keepalive
        self._record_field(line=line)
        idle = (False, None)
        return idle

    def _record_field(self, *, line: str) -> None:
        """Record an event or data SSE field line into the current buffer.

        Args:
            line: Non-empty non-comment SSE line.
        Return:
            None.
        """
        if line.startswith("event:"):
            self._event_name = line[6:].strip()
            return
        if line.startswith("data:"):
            raw_value = line[5:]
            trimmed = raw_value[1:] if raw_value.startswith(" ") else raw_value
            self._data_lines.append(trimmed)

    def flush_pending(self) -> UpstreamSseFrame | None:
        """Emit and clear any buffered event frame if fields are present.

        Args:
            None.
        Return:
            Completed UpstreamSseFrame or None when the buffer is empty.
        """
        if not self._event_name and not self._data_lines:
            return None
        frame = UpstreamSseFrame(
            event_name=self._event_name or "message",
            data="\n".join(self._data_lines),
        )
        self._event_name = ""
        self._data_lines = []
        result = frame
        return result
