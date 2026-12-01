"""Gateway-owned HTTP header, value, and media-type vocabularies for SSE streaming."""

from enum import StrEnum


class SseHeaderNameEnum(StrEnum):
    """Standard HTTP header names used by Gateway SSE transport."""

    ACCEPT = "accept"
    ACCEPT_ENCODING = "accept-encoding"
    CACHE_CONTROL = "cache-control"
    CONTENT_ENCODING = "content-encoding"
    CONTENT_TYPE = "content-type"
    X_ACCEL_BUFFERING = "x-accel-buffering"


class SseHeaderValueEnum(StrEnum):
    """Standard HTTP header values used by Gateway SSE transport."""

    IDENTITY = "identity"
    NO_CACHE = "no-cache"
    PROXY_BUFFERING_DISABLED = "no"


class SseMediaTypeEnum(StrEnum):
    """Media types emitted and accepted for Gateway SSE streams."""

    EVENT_STREAM = "text/event-stream"
