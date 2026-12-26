"""Request-owned transport for the Orchestration workspace event stream."""

import ssl
from collections.abc import Mapping
from contextlib import AsyncExitStack
from functools import cache
from uuid import UUID

import httpx

from app.shared.filter_module.realtime_header_filter import RealtimeStreamHeaderFilter
from app.shared.ingredient_element.orchestration.realtime_enums import (
    RealtimeCacheControlEnum,
    RealtimeContentEncodingEnum,
    RealtimeHeaderNameEnum,
    RealtimeMediaTypeEnum,
    RealtimeSourceReadTimeoutSecondsEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import encode_json


@cache
def _shared_ssl_context() -> ssl.SSLContext:
    """Load the CA bundle once: it blocks the event loop for about 4 ms per client."""
    return httpx.create_ssl_context(trust_env=False)


def _build_discussion_stream_headers(
    *,
    authorization: str | None,
    has_json_body: bool,
) -> httpx.Headers:
    """Build headers for one Orchestration Discussion SSE request.

    Args:
        authorization: Optional forwarded bearer credential.
        has_json_body: True when the upstream request carries a JSON body.
    Return:
        Headers configured for identity-encoded SSE streaming.
    """
    headers = httpx.Headers(
        {
            RealtimeHeaderNameEnum.ACCEPT.value: RealtimeMediaTypeEnum.EVENT_STREAM.value,
            RealtimeHeaderNameEnum.ACCEPT_ENCODING.value: (
                RealtimeContentEncodingEnum.IDENTITY.value
            ),
        }
    )
    if has_json_body:
        headers["Content-Type"] = "application/json"
    if authorization is not None:
        headers["Authorization"] = authorization
    return headers


class OrchestrationEventCalling:
    """Open one bounded, request-owned Orchestration SSE connection."""

    def __init__(
        self,
        base_url: str,
        authorization: str | None,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None,
    ) -> None:
        """Bind the origin, caller credential, runtime bound, and test transport.

        Args:
            base_url: Validated Orchestration origin without an API prefix.
            authorization: Request-scoped bearer value for Orchestration.
            timeout_seconds: Runtime bound for connection, write, and pool phases.
            transport: Optional transport used by loopback contract tests.
        Return:
            None.
        """
        self._base_url = base_url.rstrip("/")
        self._authorization = authorization
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._resources = AsyncExitStack()
        self._opened = False

    @staticmethod
    def _build_request_headers(
        authorization: str | None,
        last_event_id: str | None,
        session_id: str | None,
    ) -> httpx.Headers:
        """Build caller-owned headers for one workspace subscription.

        Args:
            authorization: Request-scoped bearer value for Orchestration.
            last_event_id: Optional source resume cursor to forward unchanged.
            session_id: Optional source workspace-read selector to forward unchanged.
        Return:
            Headers isolated to this event-stream request.
        """
        fixed_headers = (
            (RealtimeHeaderNameEnum.ACCEPT.value, RealtimeMediaTypeEnum.EVENT_STREAM.value),
            (
                RealtimeHeaderNameEnum.ACCEPT_ENCODING.value,
                RealtimeContentEncodingEnum.IDENTITY.value,
            ),
            (
                RealtimeHeaderNameEnum.CACHE_CONTROL.value,
                RealtimeCacheControlEnum.NO_CACHE.value,
            ),
        )
        headers = httpx.Headers(fixed_headers)
        optional_headers = RealtimeStreamHeaderFilter(
            authorization=authorization,
            last_event_id=last_event_id,
            session_id=session_id,
        ).to_headers()
        headers.update(optional_headers)
        result = headers
        return result

    async def open_events(
        self,
        workspace_id: UUID,
        last_event_id: str | None,
        session_id: str | None,
    ) -> httpx.Response:
        """Open the source response before the Gateway starts SSE headers.

        Args:
            workspace_id: Workspace scope selected by the Gateway route.
            last_event_id: Optional source cursor selected by the caller.
            session_id: Optional source workspace-read selector.
        Return:
            Open upstream response whose body is consumed by the Gateway stream.
        """
        result = await self._open_stream(
            method="GET",
            path=f"/v1/workspaces/{workspace_id}/events",
            headers=self._build_request_headers(
                authorization=self._authorization,
                last_event_id=last_event_id,
                session_id=session_id,
            ),
            content=None,
            read_timeout_seconds=RealtimeSourceReadTimeoutSecondsEnum.IDLE_TIMEOUT_SECONDS,
        )
        return result

    async def _open_stream(
        self,
        *,
        method: str,
        path: str,
        headers: httpx.Headers,
        content: bytes | None,
        read_timeout_seconds: float | None,
    ) -> httpx.Response:
        """Open the one stream this caller may own on its dedicated HTTP client.

        Args:
            method: HTTP method.
            path: Relative Orchestration SSE path.
            headers: Request headers isolated to this stream.
            content: Encoded JSON request body, or None.
            read_timeout_seconds: Idle read bound, or None for an unbounded read.
        Return:
            Open streaming httpx.Response managed by ``self._resources``.
        """
        if self._opened:
            raise RuntimeError("Orchestration event caller can open only one stream")
        self._opened = True
        client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
            timeout=httpx.Timeout(
                connect=self._timeout_seconds,
                read=read_timeout_seconds,
                write=self._timeout_seconds,
                pool=self._timeout_seconds,
            ),
            transport=self._transport,
            verify=_shared_ssl_context(),
            trust_env=False,
            follow_redirects=False,
        )
        try:
            await self._resources.enter_async_context(client)
            request = client.build_request(
                method=method,
                url=f"{self._base_url}{path}",
                content=content,
                headers=headers,
            )
            response = await client.send(request, stream=True, auth=None)
            self._resources.push_async_callback(response.aclose)
        except BaseException:
            await self.aclose()
            raise
        return response

    async def _open_discussion_sse_response(
        self,
        *,
        method: str,
        path: str,
        body: Mapping[str, JsonValue] | None,
    ) -> httpx.Response:
        """Open one unbounded-read Orchestration Discussion SSE stream.

        Args:
            method: HTTP method (``GET`` or ``POST``).
            path: Relative Orchestration discussion SSE path.
            body: Optional JSON request body encoded strictly when present.
        Return:
            Open streaming httpx.Response managed by ``self._resources``.
        """
        result = await self._open_stream(
            method=method,
            path=path,
            headers=_build_discussion_stream_headers(
                authorization=self._authorization,
                has_json_body=body is not None,
            ),
            content=encode_json(value=body) if body is not None else None,
            read_timeout_seconds=None,
        )
        return result

    async def open_discussion_stream(self, *, session_id: str) -> httpx.Response:
        """Open the upstream Discussion Arena SSE stream for one session.

        Args:
            session_id: Validated Discussion session identifier.
        Return:
            Streaming httpx.Response closed via ``aclose()``.
        """
        result = await self._open_discussion_sse_response(
            method="GET",
            path=f"/v1/discussions/{session_id}/stream",
            body=None,
        )
        return result

    async def open_discussion_plan_handoff_stream(
        self,
        *,
        session_id: str,
        body: Mapping[str, JsonValue],
    ) -> httpx.Response:
        """Open the upstream Moderator live planning SSE stream for one session.

        Args:
            session_id: Validated Discussion session identifier.
            body: Serialized PlanDiscussionHandoffRequest JSON payload.
        Return:
            Streaming httpx.Response closed via ``aclose()``.
        """
        result = await self._open_discussion_sse_response(
            method="POST",
            path=f"/v1/discussions/{session_id}/plan-handoff/stream",
            body=body,
        )
        return result

    async def aclose(self) -> None:
        """Close the active source response and its dedicated HTTP client once.

        Args:
            None.
        Return:
            None.
        """
        await self._resources.aclose()
