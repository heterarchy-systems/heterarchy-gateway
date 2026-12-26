"""Forge API caller inheriting BaseCalling."""

from collections.abc import Mapping
from typing import override
from urllib.parse import quote
from uuid import UUID

import httpx

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.ingredient_element.gateway.request_trace_enums import (
    UpstreamOutcome,
)
from app.shared.tracing.request_trace import RequestTrace
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
    UpstreamJsonExchange,
)


class ForgeCalling(BaseCalling):
    """HTTP caller for the upstream Forge service."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        trace: RequestTrace | None,
        *,
        authorization: str | None,
    ) -> None:
        """Initialize the Forge API caller.

        Args:
            client: Shared asynchronous HTTP client.
            base_url: Root URL for the upstream Forge API.
            trace: Optional request-scoped trace recorder.
            authorization: Optional request-scoped bearer authorization value.
        Return:
            None.
        """
        super().__init__(
            client=client,
            base_url=base_url,
            service_name="forge",
            trace=trace,
            authorization=authorization,
        )

    async def call_command(
        self,
        op: ForgeCommandOpEnum,
        request_id: UUID,
        envelope: Mapping[str, JsonValue],
    ) -> UpstreamJsonExchange:
        """Execute one versioned Forge command and preserve its HTTP status.

        Args:
            op: Closed Forge command operation used in the endpoint path.
            request_id: Caller-supplied request identity to retain on transport failures.
            envelope: Typed Forge command request envelope.
        Return:
            Upstream status and decoded JSON value.
        """
        try:
            result = await self.execute_json_exchange(
                method="POST",
                path=f"/commands/{quote(op.value, safe='')}",
                body=envelope,
                params=None,
                policy=DEFAULT_UPSTREAM_EXCHANGE_POLICY,
            )
        except ForgeExcept as error:
            raise ForgeExcept(
                status_code=error.status_code,
                code=error.code,
                message=error.message,
                retryable=False,
                request_id=request_id,
            ) from error
        return result

    async def probe_readiness(
        self,
        *,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Probe Forge origin ``GET /readyz`` within a bounded timeout without forwarding auth.

        Args:
            timeout_seconds: Bounded readiness probe timeout in seconds.
            max_response_bytes: Maximum response body size accepted in bytes.
        Return:
            Upstream HTTP status code and decoded JSON readiness payload.
        """
        origin_url = str(httpx.URL(self._base_url).copy_with(raw_path=b"")).rstrip("/")
        probe_caller = ForgeCalling(
            client=self._client,
            base_url=origin_url,
            trace=self._trace,
            authorization=None,
        )
        result = await probe_caller.execute_json_exchange(
            method="GET",
            path="/readyz",
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
            params=None,
            body=None,
        )
        return result

    def record_unknown_outcome(self) -> None:
        """Mark the latest Forge exchange as an unresolved admitted command.

        Args:
            None.
        Return:
            None.
        """
        if self._trace is not None:
            self._trace.record_upstream_outcome(
                service_name="forge",
                outcome=UpstreamOutcome.UNKNOWN,
                error="Forge returned UNKNOWN_OUTCOME; readback is required",
            )

    def with_trace(
        self,
        trace: RequestTrace,
    ) -> ForgeCalling:
        """Create a request-traced Forge caller sharing this client and base URL.

        Args:
            trace: Request-scoped trace recorder.
        Return:
            Configured ForgeCalling bound to the trace.
        """
        caller = ForgeCalling(
            client=self._client,
            base_url=self._base_url,
            trace=trace,
            authorization=self._authorization,
        )
        return caller

    @override
    def _build_upstream_exception(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retryable: bool,
    ) -> ForgeExcept:
        """Construct a ForgeExcept for upstream Forge failures.

        Args:
            status_code: Public HTTP status code to emit.
            code: Stable machine-readable error code.
            message: Sanitized error explanation.
            retryable: Whether callers may retry the failed request.
        Return:
            Structured ForgeExcept instance.
        """
        result = ForgeExcept(
            status_code=status_code,
            code=code,
            message=message,
            retryable=retryable,
            request_id=None,
        )
        return result
