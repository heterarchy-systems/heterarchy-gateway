"""Bounded JSON exchange caller for the local Alexandria Obsidian HTTP API."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.ingredient_element.gateway.request_trace_enums import FailureScenario
from app.shared.tracing.request_trace import RequestTrace
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange


class AlexandriaCalling(BaseCalling):
    """HTTP JSON upstream caller targeting the local Alexandria knowledge API."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        trace: RequestTrace | None = None,
        failure_scenario: FailureScenario | None = None,
    ) -> None:
        """Initialize an Alexandria HTTP API caller over the shared pool.

        Args:
            client: Shared bounded asynchronous HTTP client from application lifespan.
            base_url: Validated origin URL of the Alexandria HTTP API.
            trace: Optional per-request trace sink.
            failure_scenario: Optional explicit BFF failure simulation selector.
        Return:
            None.
        """
        super().__init__(
            client=client,
            base_url=base_url,
            service_name="alexandria",
            trace=trace,
            failure_scenario=failure_scenario,
            authorization=None,
        )

    def with_trace(
        self,
        trace: RequestTrace,
        failure_scenario: FailureScenario | None = None,
    ) -> AlexandriaCalling:
        """Bind one per-request diagnostic trace to this Alexandria caller.

        Args:
            trace: Request-scoped diagnostic trace buffer.
            failure_scenario: Optional simulated failure mode for testing.
        Return:
            Trace-bound AlexandriaCalling sharing the underlying HTTP pool.
        """
        result = AlexandriaCalling(
            client=self._client,
            base_url=self._base_url,
            trace=trace,
            failure_scenario=failure_scenario,
        )
        return result

    async def upsert_obsidian_note(
        self,
        *,
        body: Mapping[str, JsonValue],
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Upsert one canonical Markdown ADR note in Alexandria's Obsidian vault.

        Args:
            body: Serialized ObsidianWriteNoteRequest payload.
            timeout_seconds: Bounded upstream request deadline in seconds.
            max_response_bytes: Maximum accepted response body size in bytes.
        Return:
            Upstream HTTP status code and decoded ObsidianNoteWriteResponse JSON payload.
        """
        result = await self.execute_json_exchange(
            method="POST",
            path="/obsidian/notes/upsert",
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def read_operational_readiness(
        self,
        *,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Probe Alexandria ``GET /operations/readiness`` for database, vault, and RAG status.

        Args:
            timeout_seconds: Bounded readiness probe timeout in seconds.
            max_response_bytes: Maximum accepted response body size in bytes.
        Return:
            Upstream HTTP status code and decoded operational readiness JSON payload.
        """
        result = await self.execute_json_exchange(
            method="GET",
            path="/operations/readiness",
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def retrieval_brief(
        self,
        *,
        body: Mapping[str, JsonValue],
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Retrieve a budgeted, repetition-suppressed HYBRID context brief from Alexandria.

        Args:
            body: Serialized ContextBriefRequest JSON payload.
            timeout_seconds: Bounded auxiliary retrieval deadline in seconds (<= 1.5s for G3).
            max_response_bytes: Maximum accepted response body size in bytes.
        Return:
            Upstream HTTP status code and decoded ContextBriefResponse JSON payload.
        """
        result = await self.execute_json_exchange(
            method="POST",
            path="/memory/contexts/retrieval/brief",
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result
