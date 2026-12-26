"""SSE streaming BFF proxy for 1:1 Organization CEO Executive Chat turns on heterarchy-runner."""

import time
from collections.abc import AsyncIterator
from uuid import UUID

import httpx
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.console.application.console_chat_stream_cancel_app import (
    _cleanup_stream_resources,
    _run_owned_close_step,
)
from app.console.application.inner_dto.console_chat_dto import RunnerChatResult
from app.console.application.mcp_registry.console_mcp_receipt_enrichment import (
    enrich_mounted_mcp_receipt_items,
    enrich_runner_chat_result_mcp_receipt,
    extract_remote_https_mcp_urls,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    reconcile_runner_mcp_config_if_needed,
)
from app.console.application.organization.console_org_ceo_room_app import (
    CeoTurnPreparation,
    finalize_ceo_chat_turn,
    prepare_ceo_chat_turn,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.chat.console_chat_schema import ConsoleChatLiveEvent
from app.console.schema.hub.console_org_control_schema import (
    CeoRoomStreamStartedEvent,
    SendCeoChatMessageRequest,
)
from app.console.utils.chat_stream_utils import (
    UpstreamSseBuffer,
    UpstreamSseFrame,
    encode_chat_sse_frame,
)
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.runner_proxy_utils import (
    parse_mounted_mcp_receipt_items,
    parse_runner_error_envelope,
    parse_runner_run_response,
    runner_http_failure_result,
    runner_transport_error_outcome,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatBudgetEnum,
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleChatSseEventEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import McpRunnerSyncStatusEnum
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.sse.sse_streaming import SSE_KEEPALIVE_BYTES, DeadlineStreamingResponse
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import decode_json, validate_json_object

_CEO_CLEANUP_GRACE_SECONDS = float(ConsoleChatBudgetEnum.CHAT_CLEANUP_GRACE_MS) / 1000.0
_VALID_CLI_PROVIDERS: tuple[str, ...] = tuple(member.value for member in ConsoleCliProviderEnum)


async def _persist_ceo_final_frame(
    *,
    database: ConsoleDatabase,
    prepared: CeoTurnPreparation,
    runner_result: RunnerChatResult,
) -> bytes:
    """Persist the CEO assistant message in a fresh DB session and encode `event: final`.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        prepared: Prepared CEO turn metadata and report snapshot.
        runner_result: Completed or failed RunnerChatResult.
    Return:
        Encoded `final` SSE frame bytes carrying CeoRoomResponse JSON.
    """
    await database.ensure_schema()
    async with database.create_session() as session:
        response = await finalize_ceo_chat_turn(
            session=session,
            prepared=prepared,
            runner_result=runner_result,
        )
    frame = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.FINAL,
        payload_json=response.model_dump_json(),
    )
    return frame


async def _decode_ceo_started_frame(*, raw_data: str, prepared: CeoTurnPreparation) -> bytes:
    """Project an upstream Runner `started` SSE event onto CeoRoomStreamStartedEvent.

    Args:
        raw_data: JSON payload emitted on upstream `event: started`.
        prepared: Prepared CEO turn context.
    Return:
        Encoded Gateway `started` SSE frame bytes including verified mounted MCP servers.
    """
    provider = ConsoleCliProviderEnum(prepared.orchestrator.cli_engine)
    model_id = prepared.orchestrator.model_id
    effect = prepared.orchestrator.reasoning_effort
    workspace_bound = prepared.workspace_bound
    try:
        decoded = decode_json(payload=raw_data.encode("utf-8"))
    except ValueError:
        decoded = None
    obj = as_json_object(value=decoded)
    mounted_mcp_servers = (
        parse_mounted_mcp_receipt_items(raw=obj.get("mounted_mcp_servers"))
        if obj is not None
        else []
    )
    mounted_mcp_servers = await enrich_mounted_mcp_receipt_items(
        items=mounted_mcp_servers,
        https_urls_by_server_id=extract_remote_https_mcp_urls(
            runner_sync_body=prepared.runner_sync_body
        ),
    )
    if obj is not None:
        raw_provider = optional_non_empty_str(value=obj.get("provider"))
        if raw_provider is not None and raw_provider in _VALID_CLI_PROVIDERS:
            provider = ConsoleCliProviderEnum(raw_provider)
        model_id = optional_non_empty_str(value=obj.get("model_id")) or model_id
        raw_bound = obj.get("workspace_bound")
        workspace_bound = raw_bound if isinstance(raw_bound, bool) else workspace_bound
    started_event = CeoRoomStreamStartedEvent(
        organization_id=prepared.organization_id,
        run_id=prepared.run_id,
        provider=provider,
        model_id=model_id,
        effect=effect,
        workspace_bound=workspace_bound,
        mounted_mcp_servers=mounted_mcp_servers,
    )
    frame = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.STARTED,
        payload_json=started_event.model_dump_json(),
    )
    return frame


def _decode_ceo_live_event_frame(*, raw_data: str) -> bytes | None:
    """Validate and re-encode one upstream Runner `cli_event` (including `mcp_bridge`).

    Args:
        raw_data: JSON payload carried in upstream `cli_event`.
    Return:
        Encoded Gateway `cli_event` SSE frame bytes, or None when invalid.
    """
    try:
        event = ConsoleChatLiveEvent.model_validate_json(raw_data)
    except ValidationError:
        return None
    frame = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.CLI_EVENT,
        payload_json=event.model_dump_json(),
    )
    return frame


async def _translate_ceo_upstream_frame(
    *,
    frame: UpstreamSseFrame,
    database: ConsoleDatabase,
    prepared: CeoTurnPreparation,
    started: float,
) -> tuple[bytes | None, bool]:
    """Translate one completed Runner SSE event into a Gateway CEO room SSE frame.

    Args:
        frame: Completed upstream SSE frame (`started`, `cli_event`, `final`).
        database: Application-scoped ConsoleDatabase owner.
        prepared: Prepared CEO turn metadata.
        started: perf_counter start timestamp.
    Return:
        Tuple of ``(encoded_sse_bytes_or_None, is_terminal_final_frame)``.
    """
    if frame.event_name == ConsoleChatSseEventEnum.STARTED.value:
        started_bytes = await _decode_ceo_started_frame(raw_data=frame.data, prepared=prepared)
        started_pair = (started_bytes, False)
        return started_pair
    if frame.event_name == ConsoleChatSseEventEnum.CLI_EVENT.value:
        live_pair = (_decode_ceo_live_event_frame(raw_data=frame.data), False)
        return live_pair
    if frame.event_name == ConsoleChatSseEventEnum.FINAL.value:
        try:
            decoded = decode_json(payload=frame.data.encode("utf-8"))
        except ValueError:
            decoded = None
        runner_result = parse_runner_run_response(
            payload=decoded,
            fallback_run_id=prepared.run_id,
            fallback_latency_ms=int((time.perf_counter() - started) * 1000),
        )
        runner_result = await enrich_runner_chat_result_mcp_receipt(
            runner_result=runner_result,
            runner_sync_body=prepared.runner_sync_body,
        )
        final_bytes = await _persist_ceo_final_frame(
            database=database,
            prepared=prepared,
            runner_result=runner_result,
        )
        final_pair = (final_bytes, True)
        return final_pair
    ignored_pair: tuple[bytes | None, bool] = (None, False)
    return ignored_pair


async def _open_ceo_runner_stream(
    *,
    runner_stream_calling: RunnerStreamCalling,
    runner_url: str,
    database: ConsoleDatabase,
    prepared: CeoTurnPreparation,
    started: float,
) -> tuple[httpx.Response | None, bytes | None, bool]:
    """Open Runner POST /v1/runs/stream or persist and return a terminal failure SSE frame.

    Args:
        runner_stream_calling: Pooled Runner SSE caller.
        runner_url: Configured Runner loopback origin for error diagnostics.
        database: Application-scoped ConsoleDatabase owner.
        prepared: Prepared CEO turn payload.
        started: perf_counter start timestamp.
    Return:
        Tuple ``(open_httpx_Response_or_None, failure_final_frame_or_None, should_cancel_remote)``.
    """
    try:
        response = await runner_stream_calling.open_run_stream(
            body=validate_json_object(value=prepared.run_payload)
        )
    except httpx.HTTPError as error:
        error_code, execution_status, _ = runner_transport_error_outcome(
            error=error,
            runner_url=runner_url,
        )
        failed = RunnerChatResult(
            run_id=prepared.run_id,
            execution_status=execution_status,
            error_code=error_code,
            raw_error_code=error_code.name,
            reply=None,
            reasoning_summary=None,
            events=(),
            diagnostic=f"Runner transport error ({type(error).__name__})",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
            mcp_receipt=None,
        )
        failure_frame = await _persist_ceo_final_frame(
            database=database,
            prepared=prepared,
            runner_result=failed,
        )
        may_have_started = not isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
        transport_triple = (None, failure_frame, may_have_started)
        return transport_triple

    if not is_http_2xx_success(status_code=response.status_code):
        status_code = response.status_code
        raw_code: str | None = None
        raw_message: str | None = None
        try:
            body_bytes = await response.aread()
            if body_bytes:
                raw_code, raw_message = parse_runner_error_envelope(
                    payload=decode_json(payload=body_bytes[:8192])
                )
        except httpx.HTTPError, ValueError:
            raw_code = None
            raw_message = None
        pending_cancel = await _run_owned_close_step(
            coro=response.aclose(),
            timeout_seconds=_CEO_CLEANUP_GRACE_SECONDS,
            step_label="ceo_non_2xx_response_aclose",
        )
        if pending_cancel is not None:
            raise pending_cancel
        http_failed = runner_http_failure_result(
            run_id=prepared.run_id,
            status_code=status_code,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        if raw_code is not None or raw_message is not None:
            http_failed = RunnerChatResult(
                run_id=http_failed.run_id,
                execution_status=http_failed.execution_status,
                error_code=http_failed.error_code,
                raw_error_code=raw_code or http_failed.raw_error_code,
                reply=None,
                reasoning_summary=None,
                events=(),
                diagnostic=raw_message or http_failed.diagnostic,
                latency_ms=http_failed.latency_ms,
                mcp_receipt=None,
            )
        http_frame = await _persist_ceo_final_frame(
            database=database,
            prepared=prepared,
            runner_result=http_failed,
        )
        http_triple = (None, http_frame, False)
        return http_triple

    opened_triple = (response, None, True)
    return opened_triple


async def _consume_ceo_sse_lines(
    *,
    response: httpx.Response,
    database: ConsoleDatabase,
    prepared: CeoTurnPreparation,
    started: float,
) -> AsyncIterator[tuple[bytes, bool]]:
    """Stream keepalive comments and translated SSE frames from an open Runner response.

    Args:
        response: Open streaming httpx.Response from Runner POST /v1/runs/stream.
        database: Application-scoped ConsoleDatabase owner.
        prepared: Prepared CEO turn metadata.
        started: perf_counter start timestamp.
    Return:
        Async iterator yielding ``(encoded_sse_bytes, is_final_frame)``.
    """
    sse_buffer = UpstreamSseBuffer()
    async for line in response.aiter_lines():
        is_keepalive, frame = sse_buffer.feed_line(line=line)
        if is_keepalive:
            yield (SSE_KEEPALIVE_BYTES, False)
        elif frame is not None:
            encoded, is_final = await _translate_ceo_upstream_frame(
                frame=frame,
                database=database,
                prepared=prepared,
                started=started,
            )
            if encoded is not None:
                yield (encoded, is_final)
    trailing = sse_buffer.flush_pending()
    if trailing is not None:
        encoded, is_final = await _translate_ceo_upstream_frame(
            frame=trailing,
            database=database,
            prepared=prepared,
            started=started,
        )
        if encoded is not None:
            yield (encoded, is_final)


async def _stream_ceo_room_events(
    *,
    database: ConsoleDatabase,
    prepared: CeoTurnPreparation,
    runner_calling: RunnerCalling,
    runner_stream_calling: RunnerStreamCalling,
    runner_url: str,
) -> AsyncIterator[bytes]:
    """Stream CEO 1:1 chat execution from Runner and persist the final reply in a fresh session.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        prepared: Pre-committed CEO turn preparation.
        runner_calling: Pooled Runner caller for MCP sync and disconnect cancellation.
        runner_stream_calling: Pooled Runner SSE stream caller.
        runner_url: Configured Runner loopback origin.
    Return:
        Async iterator yielding UTF-8 SSE frames (`started`, `cli_event`, keepalive, `final`).
    """
    started = time.perf_counter()
    response: httpx.Response | None = None
    reached_final = False
    should_cancel_remote = False
    try:
        sync_status = await reconcile_runner_mcp_config_if_needed(
            runner_calling=runner_calling,
            runner_sync_body=prepared.runner_sync_body,
        )
        if sync_status != McpRunnerSyncStatusEnum.APPLIED:
            sync_failed = RunnerChatResult(
                run_id=prepared.run_id,
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                error_code=ConsoleChatErrorCodeEnum.CLI_FAILED,
                raw_error_code="MCP_CONFIG_SYNC_PENDING",
                reply=None,
                reasoning_summary=None,
                events=(),
                diagnostic="Runner MCP configuration synchronization did not apply before stream",
                latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
                mcp_receipt=None,
            )
            yield await _persist_ceo_final_frame(
                database=database,
                prepared=prepared,
                runner_result=sync_failed,
            )
            return

        should_cancel_remote = True
        response, failure_frame, open_requires_cancel = await _open_ceo_runner_stream(
            runner_stream_calling=runner_stream_calling,
            runner_url=runner_url,
            database=database,
            prepared=prepared,
            started=started,
        )
        if failure_frame is not None or response is None:
            should_cancel_remote = open_requires_cancel
            if failure_frame is not None:
                yield failure_frame
            return

        try:
            async for encoded, is_final in _consume_ceo_sse_lines(
                response=response,
                database=database,
                prepared=prepared,
                started=started,
            ):
                yield encoded
                if is_final:
                    reached_final = True
                    should_cancel_remote = False
        except httpx.HTTPError as error:
            error_code, execution_status, _ = runner_transport_error_outcome(
                error=error,
                runner_url=runner_url,
            )
            midstream_failed = RunnerChatResult(
                run_id=prepared.run_id,
                execution_status=execution_status,
                error_code=error_code,
                raw_error_code=error_code.name,
                reply=None,
                reasoning_summary=None,
                events=(),
                diagnostic=f"Runner stream interrupted ({type(error).__name__})",
                latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
                mcp_receipt=None,
            )
            yield await _persist_ceo_final_frame(
                database=database,
                prepared=prepared,
                runner_result=midstream_failed,
            )
            return

        if not reached_final:
            eof_failed = RunnerChatResult(
                run_id=prepared.run_id,
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                error_code=ConsoleChatErrorCodeEnum.CLI_FAILED,
                raw_error_code="CLI_FAILED",
                reply=None,
                reasoning_summary=None,
                events=(),
                diagnostic="Runner stream closed before emitting final response",
                latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
                mcp_receipt=None,
            )
            yield await _persist_ceo_final_frame(
                database=database,
                prepared=prepared,
                runner_result=eof_failed,
            )
    finally:
        await _cleanup_stream_resources(
            response=response,
            runner_stream_calling=runner_stream_calling,
            runner_calling=runner_calling,
            run_id=prepared.run_id,
            reached_final=reached_final or not should_cancel_remote,
        )


class ConsoleOrgCeoRoomStreamApplication:
    """Coordinate real-time SSE streaming for 1:1 Organization CEO Executive Chat turns."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        orchestration_calling: OrchestrationCalling,
        runner_calling: RunnerCalling,
        runner_stream_calling: RunnerStreamCalling,
        runtime_settings: GatewayRuntimeSettings,
    ) -> None:
        """Bind application-scoped DB owner and pooled upstream callers.

        Args:
            database: Shared ConsoleDatabase owner for short-lived stream DB sessions.
            orchestration_calling: Request-scoped Orchestration caller.
            runner_calling: Pooled Runner JSON caller for MCP sync and cancellation.
            runner_stream_calling: Pooled Runner SSE caller.
            runtime_settings: Gateway runtime settings providing Runner loopback URL.
        Return:
            None.
        """
        self._database = database
        self._orchestration_calling = orchestration_calling
        self._runner_calling = runner_calling
        self._runner_stream_calling = runner_stream_calling
        self._runtime_settings = runtime_settings

    async def stream_message(
        self,
        *,
        organization_id: UUID,
        payload: SendCeoChatMessageRequest,
    ) -> StreamingResponse:
        """Commit owner message in a short DB session and return an SSE StreamingResponse.

        Args:
            organization_id: Target Native Organization UUID.
            payload: Validated SendCeoChatMessageRequest.
        Return:
            DeadlineStreamingResponse emitting `started`, `cli_event`, keepalive, and `final`.
        """
        await self._database.ensure_schema()
        async with self._database.create_session() as session:
            prepared = await prepare_ceo_chat_turn(
                session=session,
                orchestration_calling=self._orchestration_calling,
                organization_id=organization_id,
                payload=payload,
            )
        response = DeadlineStreamingResponse(
            _stream_ceo_room_events(
                database=self._database,
                prepared=prepared,
                runner_calling=self._runner_calling,
                runner_stream_calling=self._runner_stream_calling,
                runner_url=self._runtime_settings.runner_url,
            ),
            send_timeout_seconds=float(ConsoleChatBudgetEnum.STREAM_HEARTBEAT_SECONDS * 2),
        )
        return response
