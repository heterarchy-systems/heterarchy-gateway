"""SSE streaming BFF proxy for Codex and agy CLI chat turns on heterarchy-runner."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Coroutine
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
from fastapi import status
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.console.application.console_chat_app import (
    active_chat_timeout_seconds,
    build_runner_turn_dispatch_context,
    persist_chat_failure,
    persist_runner_outcome,
    reconcile_runner_mcp_config_if_needed,
)
from app.console.application.console_model_catalog_app import resolve_runner_effect
from app.console.application.inner_dto.console_chat_dto import RunnerTurnDispatchContext
from app.console.application.inner_dto.types.console_wire_types import RunnerRunRequestWireDict
from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.chat.console_chat_schema import (
    ConsoleChatLiveEvent,
    ConsoleChatRequest,
    ConsoleChatStreamStartedEvent,
)
from app.console.utils.chat_context_utils import resolve_chat_working_directory
from app.console.utils.chat_stream_utils import (
    UpstreamSseBuffer,
    UpstreamSseFrame,
    encode_chat_sse_frame,
)
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.runner_proxy_utils import (
    parse_runner_run_response,
    runner_http_error_outcome,
    runner_transport_error_outcome,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import (
    RunnerCalling,
    RunnerCancelOutcomeEnum,
    RunnerCancelReceipt,
    decode_runner_cancel_exchange,
)
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatBudgetEnum,
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleChatSseEventEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import McpRunnerSyncStatusEnum
from app.shared.sse.sse_streaming import SSE_KEEPALIVE_BYTES, DeadlineStreamingResponse
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import decode_json, validate_json_object
from app.shared.types.upstream_exchange import UpstreamJsonExchange
from app.shared.utils.model_policy import NATIVE_RUNNER_EFFORTS

_LOGGER = logging.getLogger(__name__)
_CHAT_CLEANUP_GRACE_SECONDS = float(ConsoleChatBudgetEnum.CHAT_CLEANUP_GRACE_MS) / 1000.0
_VALID_CLI_PROVIDERS: tuple[str, ...] = tuple(member.value for member in ConsoleCliProviderEnum)


async def _persist_failure_frame(
    *,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    error_code: ConsoleChatErrorCodeEnum,
    execution_status: ConsoleChatExecutionStatusEnum,
    started: float,
    raw_error_code: str | None = None,
    runner_unreachable_url: str | None = None,
) -> bytes:
    """Persist an actionable CLI failure in a fresh session and encode the terminal SSE frame.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        request: Validated console chat request.
        error_code: Classified CLI error category.
        execution_status: unavailable or failed execution status.
        started: perf_counter timestamp when the request began.
        raw_error_code: Optional Runner uppercase error code.
        runner_unreachable_url: Runner origin when unreachable.
    Return:
        Encoded `final` SSE frame bytes.
    """
    await database.ensure_schema()
    async with database.create_session() as session:
        response = await persist_chat_failure(
            session=session,
            request=request,
            error_code=error_code,
            execution_status=execution_status,
            started=started,
            raw_error_code=raw_error_code,
            runner_unreachable_url=runner_unreachable_url,
        )
    result = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.FINAL,
        payload_json=response.model_dump_json(),
    )
    return result


async def _prepare_stream_payload(
    *,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    run_id: str,
    workspace_cwd: Path | None,
    timeout_seconds: float | None,
    runner_effect: str | None = None,
) -> RunnerTurnDispatchContext:
    """Prepare one RunRequest payload and optional MCP sync body using a short-lived DB session.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        request: Validated console chat request.
        run_id: Gateway-generated run identifier.
        workspace_cwd: Verified working directory path or None.
        timeout_seconds: Optional configured turn timeout in seconds.
        runner_effect: Optional translated native CLI runner effort token.
    Return:
        RunnerTurnDispatchContext ready for Runner reconciliation and POST /v1/runs/stream.
    """
    await database.ensure_schema()
    async with database.create_session() as session:
        result = await build_runner_turn_dispatch_context(
            session=session,
            request=request,
            run_id=run_id,
            workspace_cwd=workspace_cwd,
            timeout_seconds=timeout_seconds,
            runner_effect=runner_effect,
        )
    return result


def _decode_started_frame(
    *,
    raw_data: str,
    request: ConsoleChatRequest,
    workspace_bound: bool,
) -> bytes:
    """Project an upstream Runner `started` SSE event onto ConsoleChatStreamStartedEvent.

    Args:
        raw_data: JSON text carried in the upstream `started` event.
        request: Original ConsoleChatRequest owning thread_id.
        workspace_bound: Gateway-verified workspace binding state.
    Return:
        Encoded Gateway `started` SSE frame bytes.
    """
    provider = request.provider
    model_id = request.model_id
    effect = request.effect
    bound = workspace_bound
    web_search_enabled = request.enable_web_search
    try:
        decoded = decode_json(payload=raw_data.encode("utf-8"))
    except ValueError:
        decoded = None
    obj = as_json_object(value=decoded)
    if obj is not None:
        raw_provider = optional_non_empty_str(value=obj.get("provider"))
        if raw_provider is not None and raw_provider in _VALID_CLI_PROVIDERS:
            provider = ConsoleCliProviderEnum(raw_provider)
        model_id = optional_non_empty_str(value=obj.get("model_id")) or model_id
        raw_effect = optional_non_empty_str(value=obj.get("effect"))
        if raw_effect is not None and request.effect.strip().lower() in NATIVE_RUNNER_EFFORTS:
            effect = raw_effect
        raw_bound = obj.get("workspace_bound")
        bound = raw_bound if isinstance(raw_bound, bool) else bound
        raw_search = obj.get("web_search_enabled")
        web_search_enabled = raw_search if isinstance(raw_search, bool) else web_search_enabled
    started_event = ConsoleChatStreamStartedEvent(
        thread_id=request.thread_id,
        provider=provider,
        model_id=model_id,
        effect=effect,
        workspace_bound=bound,
        web_search_enabled=web_search_enabled,
    )
    result = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.STARTED,
        payload_json=started_event.model_dump_json(),
    )
    return result


def _decode_live_event_frame(*, raw_data: str) -> bytes | None:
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


async def _decode_and_persist_final_frame(
    *,
    raw_data: str,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    run_id: str,
    timeout_seconds: float | None,
    started: float,
) -> bytes:
    """Parse upstream `final` CliRunResponse, persist chat turn, and encode Gateway `final` frame.

    Args:
        raw_data: JSON payload emitted by Runner `event: final`.
        database: Application-scoped ConsoleDatabase owner.
        request: Validated console chat request.
        run_id: Fallback run identifier.
        timeout_seconds: Active per-turn CLI timeout.
        started: perf_counter start timestamp.
    Return:
        Encoded Gateway `final` SSE frame bytes carrying persisted ConsoleChatResponse.
    """
    try:
        decoded = decode_json(payload=raw_data.encode("utf-8"))
    except ValueError:
        decoded = None
    runner_result = parse_runner_run_response(
        payload=decoded,
        fallback_run_id=run_id,
        fallback_latency_ms=int((time.perf_counter() - started) * 1000),
    )
    await database.ensure_schema()
    async with database.create_session() as session:
        final_response = await persist_runner_outcome(
            session=session,
            request=request,
            runner_result=runner_result,
            timeout_seconds=timeout_seconds,
        )
    result = encode_chat_sse_frame(
        event=ConsoleChatSseEventEnum.FINAL,
        payload_json=final_response.model_dump_json(),
    )
    return result


async def _translate_upstream_frame(
    *,
    frame: UpstreamSseFrame,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    run_id: str,
    workspace_bound: bool,
    timeout_seconds: float | None,
    started: float,
) -> tuple[bytes | None, bool]:
    """Translate one completed Runner SSE event into a Gateway SSE byte frame.

    Args:
        frame: Completed upstream SSE frame (`started`, `cli_event`, `final`).
        database: Application-scoped ConsoleDatabase owner.
        request: Original ConsoleChatRequest.
        run_id: Gateway-generated run identifier.
        workspace_bound: True when local project directory was bound.
        timeout_seconds: Active CLI turn timeout.
        started: perf_counter start timestamp.
    Return:
        Tuple of (encoded_sse_bytes_or_None, is_terminal_final_frame).
    """
    if frame.event_name == ConsoleChatSseEventEnum.STARTED.value:
        started_pair = (
            _decode_started_frame(
                raw_data=frame.data,
                request=request,
                workspace_bound=workspace_bound,
            ),
            False,
        )
        return started_pair
    if frame.event_name == ConsoleChatSseEventEnum.CLI_EVENT.value:
        live_pair = (_decode_live_event_frame(raw_data=frame.data), False)
        return live_pair
    if frame.event_name == ConsoleChatSseEventEnum.FINAL.value:
        final_bytes = await _decode_and_persist_final_frame(
            raw_data=frame.data,
            database=database,
            request=request,
            run_id=run_id,
            timeout_seconds=timeout_seconds,
            started=started,
        )
        final_pair = (final_bytes, True)
        return final_pair
    ignored_pair: tuple[bytes | None, bool] = (None, False)
    return ignored_pair


async def _open_runner_stream_or_failure(
    *,
    runner_stream_calling: RunnerStreamCalling,
    runner_url: str,
    payload: RunnerRunRequestWireDict,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    started: float,
) -> tuple[httpx.Response | None, bytes | None, bool]:
    """Open POST /v1/runs/stream or persist and return a terminal failure SSE frame.

    Args:
        runner_stream_calling: Pooled Runner SSE caller.
        runner_url: Configured Runner loopback origin for error messages.
        payload: Serialized RunRequest JSON body.
        database: Application-scoped ConsoleDatabase owner.
        request: Original ConsoleChatRequest.
        started: perf_counter start timestamp.
    Return:
        Tuple of ``(open_httpx_Response_or_None, failure_final_frame_or_None, should_cancel_remote)``.
    """
    try:
        response = await runner_stream_calling.open_run_stream(
            body=validate_json_object(value=payload)
        )
    except httpx.HTTPError as error:
        error_code, execution_status, unreachable_url = runner_transport_error_outcome(
            error=error,
            runner_url=runner_url,
        )
        failure_frame = await _persist_failure_frame(
            database=database,
            request=request,
            error_code=error_code,
            execution_status=execution_status,
            started=started,
            runner_unreachable_url=unreachable_url,
        )
        may_have_started = not isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
        transport_triple = (None, failure_frame, may_have_started)
        return transport_triple

    if not is_http_2xx_success(status_code=response.status_code):
        status_code = response.status_code
        pending_cancel = await _run_owned_close_step(
            coro=response.aclose(),
            timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
            step_label="non_2xx_response_aclose",
        )
        if pending_cancel is not None:
            raise pending_cancel
        error_code, execution_status = runner_http_error_outcome(status_code=status_code)
        http_frame = await _persist_failure_frame(
            database=database,
            request=request,
            error_code=error_code,
            execution_status=execution_status,
            started=started,
        )
        http_triple = (None, http_frame, False)
        return http_triple

    opened_triple = (response, None, True)
    return opened_triple


async def _consume_upstream_sse_lines(
    *,
    response: httpx.Response,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    run_id: str,
    workspace_bound: bool,
    timeout_seconds: float | None,
    started: float,
) -> AsyncIterator[tuple[bytes, bool]]:
    """Stream keepalive comments and translated SSE frames from an open Runner response.

    Args:
        response: Open streaming httpx.Response from POST /v1/runs/stream.
        database: Application-scoped ConsoleDatabase owner.
        request: Original ConsoleChatRequest.
        run_id: Gateway-generated run identifier.
        workspace_bound: True when workspace_path was bound.
        timeout_seconds: Active per-turn CLI timeout.
        started: perf_counter start timestamp.
    Return:
        Async iterator yielding (encoded_sse_bytes, is_final_frame).
    """
    sse_buffer = UpstreamSseBuffer()
    async for line in response.aiter_lines():
        is_keepalive, frame = sse_buffer.feed_line(line=line)
        if is_keepalive:
            yield (SSE_KEEPALIVE_BYTES, False)
        elif frame is not None:
            encoded, is_final = await _translate_upstream_frame(
                frame=frame,
                database=database,
                request=request,
                run_id=run_id,
                workspace_bound=workspace_bound,
                timeout_seconds=timeout_seconds,
                started=started,
            )
            if encoded is not None:
                yield (encoded, is_final)
    trailing = sse_buffer.flush_pending()
    if trailing is not None:
        encoded, is_final = await _translate_upstream_frame(
            frame=trailing,
            database=database,
            request=request,
            run_id=run_id,
            workspace_bound=workspace_bound,
            timeout_seconds=timeout_seconds,
            started=started,
        )
        if encoded is not None:
            yield (encoded, is_final)


async def _run_owned_close_step(
    *,
    coro: Coroutine[None, None, None],
    timeout_seconds: float,
    step_label: str,
) -> asyncio.CancelledError | None:
    """Execute one isolated close coroutine inside an owned task and join before returning.

    Uses ``anyio.CancelScope(shield=True)`` to avoid repeated Starlette task-group cancel
    interrupts on disconnect AND an explicit re-cancellation capture loop so direct
    ``asyncio.Task.cancel()`` still completes cleanup and re-propagates the original cancel.
    Because the owned task is unconditionally joined before return, this budget does NOT
    guarantee an absolute wall-clock upper bound against a non-cooperative task.

    Args:
        coro: Close coroutine owned and awaited to completion or cancellation.
        timeout_seconds: Delivery/close wait budget before cancelling the owned task.
        step_label: Fixed diagnostic label logged when close fails cleanly.
    Return:
        First external ``asyncio.CancelledError`` observed during wait/join, or None.
    """
    deadline = time.monotonic() + timeout_seconds
    pending_cancel: asyncio.CancelledError | None = None
    task = asyncio.create_task(coro)
    try:
        with anyio.CancelScope(shield=True):
            while not task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                try:
                    await asyncio.wait({task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not task.done():
            task.cancel()
            # Unconditional join guarantees zero leaked request-owned tasks; does not
            # guarantee an absolute wall-clock bound for non-cooperative tasks.
            with anyio.CancelScope(shield=True):
                while not task.done():
                    try:
                        await asyncio.wait({task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if not task.cancelled():
        task_error = task.exception()
        if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
            raise task_error
        if isinstance(task_error, Exception):
            _LOGGER.warning(
                "chat_stream_cleanup_step_failed step=%s error_type=%s",
                step_label,
                type(task_error).__name__,
            )
    return pending_cancel


def _classify_cancel_exception(
    *,
    run_id: str,
    error: Exception,
) -> RunnerCancelReceipt:
    """Map a failed remote cancel call into an unconfirmed RunnerCancelReceipt.

    Args:
        run_id: Target Runner run identifier.
        error: Exception raised by ``RunnerCalling.cancel_run``.
    Return:
        RunnerCancelReceipt with outcome ``cancel_unconfirmed`` and a closed reason tag.
    """
    http_status: int | None = None
    reason = "error"
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        reason = "timeout"
    elif isinstance(error, BaseExcept):
        http_status = error.status_code
        if error.status_code == status.HTTP_504_GATEWAY_TIMEOUT:
            reason = "timeout"
        elif error.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
            reason = "http_5xx"
        else:
            reason = f"http_{error.status_code}"
    elif isinstance(error, (httpx.HTTPError, OSError)):
        reason = "transport_error"
    result = RunnerCancelReceipt(
        outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
        reason=reason,
        http_status=http_status,
        run_id=run_id,
        run_id_matched=False,
        cancelled=None,
    )
    return result


def _log_cancel_receipt(*, receipt: RunnerCancelReceipt) -> None:
    """Emit structured metadata logs for Runner cancel outcomes without sensitive payloads.

    Args:
        receipt: Classified RunnerCancelReceipt for the aborted chat run.
    Return:
        None.
    """
    log_extra = {
        "run_id": receipt.run_id,
        "cancel_outcome": receipt.outcome.value,
        "reason": receipt.reason,
        "http_status": receipt.http_status,
    }
    if receipt.outcome == RunnerCancelOutcomeEnum.CANCEL_SIGNAL_ACCEPTED:
        _LOGGER.info(
            "chat_stream_remote_cancel_signal_accepted run_id=%s outcome=%s status=%s",
            receipt.run_id,
            receipt.outcome.value,
            receipt.http_status,
            extra=log_extra,
        )
        return
    _LOGGER.warning(
        "chat_stream_remote_cancel_unconfirmed run_id=%s outcome=%s reason=%s status=%s",
        receipt.run_id,
        receipt.outcome.value,
        receipt.reason,
        receipt.http_status,
        extra=log_extra,
    )


async def _deliver_remote_cancel(
    *,
    runner_calling: RunnerCalling,
    run_id: str,
    grace_seconds: float,
) -> tuple[RunnerCancelReceipt, asyncio.CancelledError | None]:
    """Deliver ``POST /v1/runs/{run_id}/cancel`` within ``CHAT_CLEANUP_GRACE_MS`` and join.

    ``CHAT_CLEANUP_GRACE_MS`` (500ms) is the remote cancel delivery budget owned by this
    cleanup frame. This frame creates and unconditionally joins the cancel task before
    returning so zero request-owned tasks leak; it does NOT guarantee an absolute
    wall-clock upper bound against a non-cooperative task that ignores cancellation.

    Args:
        runner_calling: Pooled Runner JSON caller.
        run_id: Target Runner run identifier to signal cancellation for.
        grace_seconds: Remote cancel delivery budget in seconds.
    Return:
        Tuple of ``(RunnerCancelReceipt, first_observed_CancelledError_or_None)``.
    """
    deadline = time.monotonic() + grace_seconds
    pending_cancel: asyncio.CancelledError | None = None
    cancel_task: asyncio.Task[UpstreamJsonExchange] = asyncio.create_task(
        runner_calling.cancel_run(run_id=run_id, timeout_seconds=grace_seconds)
    )
    try:
        with anyio.CancelScope(shield=True):
            while not cancel_task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                try:
                    await asyncio.wait({cancel_task}, timeout=remaining)
                except asyncio.CancelledError as cancel_error:
                    if pending_cancel is None:
                        pending_cancel = cancel_error
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            # Unconditional join guarantees task ownership with zero orphaned cancel tasks;
            # non-cooperative tasks have no absolute wall-clock ceiling.
            with anyio.CancelScope(shield=True):
                while not cancel_task.done():
                    try:
                        await asyncio.wait({cancel_task})
                    except asyncio.CancelledError as cancel_error:
                        if pending_cancel is None:
                            pending_cancel = cancel_error

    if cancel_task.cancelled():
        receipt = RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="timeout",
            http_status=None,
            run_id=run_id,
            run_id_matched=False,
            cancelled=None,
        )
    else:
        task_error = cancel_task.exception()
        if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
            raise task_error
        if isinstance(task_error, Exception):
            receipt = _classify_cancel_exception(run_id=run_id, error=task_error)
        else:
            receipt = decode_runner_cancel_exchange(
                expected_run_id=run_id,
                exchange=cancel_task.result(),
            )
    _log_cancel_receipt(receipt=receipt)
    result = (receipt, pending_cancel)
    return result


async def _cleanup_stream_resources(
    *,
    response: httpx.Response | None,
    runner_stream_calling: RunnerStreamCalling,
    runner_calling: RunnerCalling,
    run_id: str,
    reached_final: bool,
) -> None:
    """Close response, stream caller, and signal remote cancel in three isolated steps.

    Each step runs in an independent exception-isolated owned task and joins before
    returning. Re-cancellation during cleanup is recorded and re-propagated only after
    all cleanup steps finish. ``CHAT_CLEANUP_GRACE_MS=500`` bounds remote cancel delivery
    attempt time, without guaranteeing an absolute ceiling for non-cooperative tasks.

    Args:
        response: Open upstream streaming httpx.Response, or None if aborted before open.
        runner_stream_calling: Pooled Runner SSE stream caller.
        runner_calling: Pooled Runner JSON caller used for POST /v1/runs/{run_id}/cancel.
        run_id: Active Runner run identifier.
        reached_final: Whether the stream ended cleanly without requiring remote cancel.
    Return:
        None.
    """
    pending_cancel: asyncio.CancelledError | None = None

    # Step 1: Close upstream streaming response (isolated).
    if response is not None:
        step1_cancel = await _run_owned_close_step(
            coro=response.aclose(),
            timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
            step_label="response_aclose",
        )
        if pending_cancel is None:
            pending_cancel = step1_cancel

    # Step 2: Close Runner stream caller (isolated).
    step2_cancel = await _run_owned_close_step(
        coro=runner_stream_calling.aclose(),
        timeout_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        step_label="runner_stream_calling_aclose",
    )
    if pending_cancel is None:
        pending_cancel = step2_cancel

    # Step 3: Deliver remote cancel within CHAT_CLEANUP_GRACE_MS=500 budget (isolated).
    if not reached_final:
        _receipt, step3_cancel = await _deliver_remote_cancel(
            runner_calling=runner_calling,
            run_id=run_id,
            grace_seconds=_CHAT_CLEANUP_GRACE_SECONDS,
        )
        if pending_cancel is None:
            pending_cancel = step3_cancel

    if pending_cancel is not None:
        raise pending_cancel


async def stream_chat_turn_sse(
    *,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    runner_calling: RunnerCalling,
    runner_stream_calling: RunnerStreamCalling,
    runner_url: str,
    workspace_cwd: Path | None = None,
    runner_effect: str | None = None,
    orchestration_calling: OrchestrationCalling | None = None,
) -> AsyncIterator[bytes]:
    """Proxy live CLI activity from Runner /v1/runs/stream and persist final turn results.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        request: Validated console chat request.
        runner_calling: Pooled Runner caller used for disconnect cancellation.
        runner_stream_calling: Pooled Runner SSE caller.
        runner_url: Configured Runner loopback origin for error messages.
        workspace_cwd: Pre-resolved local directory or None.
        runner_effect: Optional pre-resolved native CLI runner effort token.
        orchestration_calling: Optional Orchestration caller for custom effect resolution.
    Return:
        Async iterator yielding UTF-8 SSE frames (`started`, `cli_event`, keepalive, `final`).
    """
    started = time.perf_counter()
    resolved_cwd = (
        workspace_cwd
        if workspace_cwd is not None
        else resolve_chat_working_directory(workspace_path=request.workspace_path)
    )
    resolved_effect = (
        runner_effect
        if runner_effect is not None
        else await resolve_runner_effect(
            effect=request.effect,
            orchestration_calling=orchestration_calling,
        )
    )
    run_id = f"run-{uuid4().hex}"
    timeout_seconds = active_chat_timeout_seconds()
    dispatch_context = await _prepare_stream_payload(
        database=database,
        request=request,
        run_id=run_id,
        workspace_cwd=resolved_cwd,
        timeout_seconds=timeout_seconds,
        runner_effect=resolved_effect,
    )

    response: httpx.Response | None = None
    reached_final = False
    should_cancel_remote = False
    try:
        sync_status = await reconcile_runner_mcp_config_if_needed(
            runner_calling=runner_calling,
            runner_sync_body=dispatch_context.runner_sync_body,
        )
        if sync_status != McpRunnerSyncStatusEnum.APPLIED:
            yield await _persist_failure_frame(
                database=database,
                request=request,
                error_code=ConsoleChatErrorCodeEnum.CLI_FAILED,
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                started=started,
                raw_error_code="MCP_CONFIG_SYNC_PENDING",
            )
            return
        should_cancel_remote = True
        response, failure_frame, open_requires_cancel = await _open_runner_stream_or_failure(
            runner_stream_calling=runner_stream_calling,
            runner_url=runner_url,
            payload=dispatch_context.run_payload,
            database=database,
            request=request,
            started=started,
        )
        if failure_frame is not None or response is None:
            should_cancel_remote = open_requires_cancel
            if failure_frame is not None:
                yield failure_frame
            return

        try:
            async for encoded, is_final in _consume_upstream_sse_lines(
                response=response,
                database=database,
                request=request,
                run_id=run_id,
                workspace_bound=resolved_cwd is not None,
                timeout_seconds=timeout_seconds,
                started=started,
            ):
                yield encoded
                if is_final:
                    reached_final = True
                    should_cancel_remote = False
        except httpx.HTTPError as error:
            error_code, execution_status, unreachable_url = runner_transport_error_outcome(
                error=error,
                runner_url=runner_url,
            )
            yield await _persist_failure_frame(
                database=database,
                request=request,
                error_code=error_code,
                execution_status=execution_status,
                started=started,
                runner_unreachable_url=unreachable_url,
            )
            return
        if not reached_final:
            yield await _persist_failure_frame(
                database=database,
                request=request,
                error_code=ConsoleChatErrorCodeEnum.CLI_FAILED,
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                started=started,
            )
    finally:
        await _cleanup_stream_resources(
            response=response,
            runner_stream_calling=runner_stream_calling,
            runner_calling=runner_calling,
            run_id=run_id,
            reached_final=reached_final or not should_cancel_remote,
        )


async def _assert_stream_provider_enabled(
    *,
    database: ConsoleDatabase,
    provider: str,
) -> None:
    """Verify the target CLI provider is enabled before opening an SSE response stream.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        provider: Requested CLI provider key.
    Return:
        None when the provider is enabled.
    """
    await database.ensure_schema()
    async with database.create_session() as session:
        await assert_cli_providers_enabled(session=session, providers=(provider,))


class ConsoleChatStreamApplication:
    """Coordinate real-time SSE streaming for Runner-backed Codex and agy CLI turns."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        runner_calling: RunnerCalling,
        runner_stream_calling: RunnerStreamCalling,
        runner_url: str,
        orchestration_calling: OrchestrationCalling | None = None,
    ) -> None:
        """Bind application-scoped DB owner and pooled Runner/Orchestration callers.

        Args:
            database: Shared ConsoleDatabase owner for short-lived stream sessions.
            runner_calling: Pooled Runner JSON caller for disconnect cancellation.
            runner_stream_calling: Pooled Runner SSE caller.
            runner_url: Configured Runner loopback origin.
            orchestration_calling: Optional Orchestration caller for custom effect resolution.
        Return:
            None.
        """
        self._database = database
        self._runner_calling = runner_calling
        self._runner_stream_calling = runner_stream_calling
        self._runner_url = runner_url
        self._orchestration_calling = orchestration_calling

    async def stream_turn(self, *, request: ConsoleChatRequest) -> StreamingResponse:
        """Validate workspace binding, resolve effect, and build an SSE StreamingResponse.

        Args:
            request: Validated console chat request.
        Return:
            StreamingResponse emitting `started`, `cli_event`, keepalive, and `final` frames.
        """
        workspace_cwd = resolve_chat_working_directory(workspace_path=request.workspace_path)
        await _assert_stream_provider_enabled(
            database=self._database,
            provider=request.provider.value,
        )
        runner_effect = await resolve_runner_effect(
            effect=request.effect,
            orchestration_calling=self._orchestration_calling,
        )
        result = DeadlineStreamingResponse(
            stream_chat_turn_sse(
                database=self._database,
                request=request,
                runner_calling=self._runner_calling,
                runner_stream_calling=self._runner_stream_calling,
                runner_url=self._runner_url,
                workspace_cwd=workspace_cwd,
                runner_effect=runner_effect,
            ),
            send_timeout_seconds=float(ConsoleChatBudgetEnum.STREAM_HEARTBEAT_SECONDS * 2),
        )
        return result
