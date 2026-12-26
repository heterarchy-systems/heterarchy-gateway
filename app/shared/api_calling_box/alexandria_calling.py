"""Bounded JSON exchange caller for the local Alexandria Obsidian HTTP API."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange


class AlexandriaCalling(BaseCalling):
    """HTTP JSON upstream caller targeting the local Alexandria knowledge API."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
    ) -> None:
        """Initialize an Alexandria HTTP API caller over the shared pool.

        Args:
            client: Shared bounded asynchronous HTTP client from application lifespan.
            base_url: Validated origin URL of the Alexandria HTTP API.
        Return:
            None.
        """
        super().__init__(
            client=client,
            base_url=base_url,
            service_name="alexandria",
            trace=None,
            authorization=None,
        )

    async def upsert_obsidian_note(
        self,
        *,
        body: Mapping[str, JsonValue],
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> UpstreamJsonExchange:
        """Upsert one canonical Markdown ADR note in Alexandria's Obsidian vault.

        Args:
            body: Serialized ObsidianWriteNoteRequest payload with ``upsert`` set to true.
            timeout_seconds: Bounded upstream request deadline in seconds.
            max_response_bytes: Maximum accepted response body size in bytes.
        Return:
            Upstream HTTP status code and decoded ObsidianNoteWriteResponse JSON payload.
        """
        result = await self.execute_json_exchange(
            method="POST",
            path="/obsidian/notes/update",
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=max_response_bytes,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
            params=None,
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
            params=None,
            body=None,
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
            params=None,
        )
        return result
