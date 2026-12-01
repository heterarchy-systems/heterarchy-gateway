"""SSE streaming caller for live CLI runs on the local heterarchy-runner daemon."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.shared.ingredient_element.gateway.sse_enums import (
    SseHeaderNameEnum,
    SseHeaderValueEnum,
    SseMediaTypeEnum,
)
from app.shared.types.base_types import JsonValue


class RunnerStreamCalling:
    """Pooled HTTP SSE caller targeting heterarchy-runner POST /v1/runs/stream."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        timeout_seconds: float,
    ) -> None:
        """Initialize the Runner SSE stream caller over the shared HTTP pool.

        Args:
            client: Shared lifespan asynchronous HTTP client.
            base_url: Validated loopback origin of heterarchy-runner.
            timeout_seconds: Connect/write/pool timeout in seconds.
        Return:
            None.
        """
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds

    async def open_run_stream(
        self,
        *,
        body: Mapping[str, JsonValue],
    ) -> httpx.Response:
        """Open a streaming POST /v1/runs/stream SSE response from heterarchy-runner.

        Args:
            body: Serialized RunRequest JSON payload.
        Return:
            Open streaming httpx.Response whose caller owns response.aclose().
        """
        timeout = httpx.Timeout(
            connect=self._timeout_seconds,
            read=None,
            write=self._timeout_seconds,
            pool=self._timeout_seconds,
        )
        request = self._client.build_request(
            method="POST",
            url=f"{self._base_url}/v1/runs/stream",
            json=body,
            headers={
                SseHeaderNameEnum.ACCEPT.value: SseMediaTypeEnum.EVENT_STREAM.value,
                SseHeaderNameEnum.ACCEPT_ENCODING.value: SseHeaderValueEnum.IDENTITY.value,
            },
            timeout=timeout,
        )
        result = await self._client.send(request, stream=True)
        return result

    async def aclose(self) -> None:
        """Finalize stream caller state while preserving the lifespan HTTP client pool.

        Args:
            None.
        Return:
            None.
        """
        return None
