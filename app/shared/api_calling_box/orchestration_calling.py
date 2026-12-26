"""Orchestration API caller inheriting BaseCalling."""

from collections.abc import Mapping
from typing import override
from uuid import UUID

import httpx

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.request_trace_enums import FailureScenario
from app.shared.ingredient_element.orchestration.realtime_enums import RealtimeHeaderNameEnum
from app.shared.tracing.request_trace import RequestTrace
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import (
    DEFAULT_UPSTREAM_EXCHANGE_POLICY,
    UpstreamExchangePolicy,
    UpstreamJsonExchange,
)


class OrchestrationCalling(BaseCalling):
    """HTTP caller for the upstream Orchestration service."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        trace: RequestTrace | None = None,
        failure_scenario: FailureScenario | None = None,
        *,
        authorization: str | None,
        session_id: str | None = None,
    ) -> None:
        """Initialize the orchestration API caller.

        Args:
            client: Shared asynchronous HTTP client.
            base_url: Root URL for the upstream Orchestration API.
            trace: Optional request-scoped trace recorder.
            failure_scenario: Optional development failure injection.
            authorization: Optional request-scoped bearer authorization value.
            session_id: Optional request-scoped Orchestration session selector header value.
        Return:
            None.
        """
        super().__init__(
            client,
            base_url,
            "orchestration",
            trace,
            failure_scenario,
            authorization=authorization,
        )
        self._session_id = session_id

    def with_trace(
        self,
        trace: RequestTrace,
        failure_scenario: FailureScenario | None = None,
    ) -> OrchestrationCalling:
        """Create a request-traced Orchestration caller sharing this client and base URL.

        Args:
            trace: Request-scoped trace recorder.
            failure_scenario: Optional development failure injection scenario.
        Return:
            Configured OrchestrationCalling bound to the trace.
        """
        caller = OrchestrationCalling(
            client=self._client,
            base_url=self._base_url,
            trace=trace,
            failure_scenario=failure_scenario,
            authorization=self._authorization,
            session_id=self._session_id,
        )
        return caller

    async def probe_readiness(
        self,
        *,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Probe Orchestration ``GET /ready`` within a bounded timeout.

        Args:
            timeout_seconds: Bounded readiness probe timeout in seconds.
            max_response_bytes: Maximum response body size accepted in bytes.
        Return:
            Upstream HTTP status code and decoded JSON readiness payload.
        """
        result = await self.execute_json_exchange(
            method="GET",
            path="/ready",
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def fetch_workspace_organizations(
        self,
        *,
        workspace_id: UUID,
        policy: UpstreamExchangePolicy | None = None,
    ) -> UpstreamJsonExchange:
        """Fetch all active Organizations linked to one workspace from Orchestration.

        Args:
            workspace_id: Canonical Orchestration workspace UUID.
            policy: Optional upstream exchange policy overriding default bounds.
        Return:
            Upstream HTTP status code and decoded JSON workspace organizations payload.
        """
        effective_policy = policy if policy is not None else DEFAULT_UPSTREAM_EXCHANGE_POLICY
        result = await self.execute_json_exchange(
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/organizations",
            policy=effective_policy,
        )
        return result

    @override
    def _build_request_headers(
        self,
        body: Mapping[str, JsonValue] | None,
    ) -> httpx.Headers:
        """Build request-local headers forwarding an optional Orchestration session selector.

        Args:
            body: Optional JSON body indicating whether a content type is needed.
        Return:
            Headers isolated to this upstream Orchestration request.
        """
        headers = super()._build_request_headers(body=body)
        if self._session_id is not None:
            headers[RealtimeHeaderNameEnum.SESSION_ID.value] = self._session_id
        result = headers
        return result

    @override
    def _build_upstream_exception(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retryable: bool,
    ) -> OrchestrationExcept:
        """Construct an OrchestrationExcept for upstream Orchestration failures.

        Args:
            status_code: Public HTTP status code to emit.
            code: Stable machine-readable error code.
            message: Sanitized error explanation.
            retryable: Whether callers may retry the failed request.
        Return:
            Structured OrchestrationExcept instance.
        """
        result = OrchestrationExcept(
            status_code=status_code,
            code=code,
            message=message,
            retryable=retryable,
        )
        return result
