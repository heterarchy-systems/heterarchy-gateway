"""Typed JSON response metadata for upstream HTTP exchanges."""

from dataclasses import dataclass

from pydantic import JsonValue


@dataclass(frozen=True, slots=True, kw_only=True)
class UpstreamJsonExchange:
    """Preserve the upstream status and any JSON root value."""

    status_code: int
    payload: JsonValue


@dataclass(frozen=True, slots=True, kw_only=True)
class UpstreamExchangePolicy:
    """Request-local byte and deadline bounds for one upstream exchange."""

    max_response_bytes: int
    max_request_bytes: int | None
    timeout_seconds: float | None
    unbounded_read_timeout: bool


DEFAULT_UPSTREAM_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=1_048_576,
    max_request_bytes=None,
    timeout_seconds=None,
    unbounded_read_timeout=False,
)
