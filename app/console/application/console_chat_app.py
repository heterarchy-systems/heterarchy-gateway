"""Console chat orchestration backed by heterarchy-runner HTTP turns and thread persistence."""

import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_cli_app import load_cli_paths
from app.console.application.console_model_catalog_app import resolve_runner_effect
from app.console.application.inner_dto.console_chat_dto import (
    RunnerChatResult,
    RunnerTurnDispatchContext,
)
from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerRunRequestWireDict,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    resolve_chat_runner_mcp_mount,
)
from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
)
from app.console.database.console_chat_orm import ChatMessageORM, ChatTurnReceiptORM
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.chat.console_chat_schema import (
    ConsoleChatDeleteResponse,
    ConsoleChatEvent,
    ConsoleChatHistoryResponse,
    ConsoleChatMessage,
    ConsoleChatRequest,
    ConsoleChatResponse,
)
from app.console.utils.chat_context_utils import (
    bound_cli_prompt_budget,
    prepend_skill_context,
    resolve_chat_working_directory,
)
from app.console.utils.chat_process_utils import (
    build_cli_prompt,
    normalized_skills,
    orm_to_chat_message,
    stage_chat_message_row,
)
from app.console.utils.runner_proxy_utils import (
    build_chat_error_reply,
    build_runner_run_payload,
    parse_runner_run_response,
    runner_http_failure_result,
    runner_http_timeout_seconds,
    runner_transport_failure_result,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatBudgetEnum,
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import validate_json_object

__all__ = [
    "ConsoleChatApplication",
    "active_chat_timeout_seconds",
    "build_runner_turn_context",
    "build_runner_turn_dispatch_context",
    "delete_chat_history",
    "load_chat_history",
    "persist_chat_failure",
    "persist_chat_result",
    "persist_runner_outcome",
    "reconcile_runner_mcp_config_if_needed",
    "run_chat_turn",
    "run_chat_turn_with_database",
]

_CHAT_PROCESS_TIMEOUT_SECONDS: float | None = None


def active_chat_timeout_seconds() -> float | None:
    """Return the optional per-turn local CLI timeout in seconds, or None for no timeout.

    Args:
        None.
    Return:
        Optional CLI timeout duration in seconds; None delegates default lifetime to Runner.
    """
    return _CHAT_PROCESS_TIMEOUT_SECONDS


async def load_chat_history(*, session: AsyncSession, thread_id: str) -> list[ConsoleChatMessage]:
    """Load the most recent persisted messages in chronological order.

    Args:
        session: Open async console database session.
        thread_id: Chat thread identifier.
    Return:
        Chronological ConsoleChatMessage list.
    """
    stmt = (
        select(ChatMessageORM)
        .where(ChatMessageORM.thread_id == thread_id)
        .order_by(ChatMessageORM.created_at_ms.desc(), ChatMessageORM.seq_id.desc())
        .limit(int(ConsoleChatBudgetEnum.HISTORY_LIMIT))
    )
    rows = list(await session.scalars(stmt))
    rows.reverse()
    result = [orm_to_chat_message(row=row) for row in rows]
    return result


async def delete_chat_history(*, session: AsyncSession, thread_id: str) -> int:
    """Delete all persisted messages and turn receipts belonging to one chat thread.

    Args:
        session: Open async console database session.
        thread_id: Chat thread identifier.
    Return:
        Number of deleted message rows.
    """
    deleted_ids = list(
        await session.scalars(
            delete(ChatMessageORM)
            .where(ChatMessageORM.thread_id == thread_id)
            .returning(ChatMessageORM.seq_id)
        )
    )
    await session.execute(
        delete(ChatTurnReceiptORM).where(ChatTurnReceiptORM.thread_id == thread_id)
    )
    await session.commit()
    result = len(deleted_ids)
    return result


async def persist_chat_result(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    reply: str,
    execution_status: ConsoleChatExecutionStatusEnum,
    latency_ms: int,
    events: tuple[ConsoleChatEvent, ...] = (),
    reasoning_summary: str | None = None,
    error_code: ConsoleChatErrorCodeEnum | None = None,
) -> ConsoleChatResponse:
    """Persist one user turn and its actual CLI reply or failure message.

    Args:
        session: Open async console database session.
        request: Validated current turn.
        reply: Actual CLI response or honest failure text.
        execution_status: completed, unavailable, or failed.
        latency_ms: Time spent running this CLI turn via Runner.
        events: Emitted CLI event metadata.
        reasoning_summary: Explicit CLI summary, when provided.
        error_code: Stable CLI error category when the run did not complete.
    Return:
        Response containing the current persisted thread.
    """
    prior = await load_chat_history(session=session, thread_id=request.thread_id)
    skills = normalized_skills(raw=request.attached_skills)
    user_at = now_epoch_ms()
    user_message = ConsoleChatMessage(
        message_id=f"msg-{uuid4().hex}",
        role="user",
        content=request.message,
        model_id=request.model_id,
        effect=request.effect,
        fast_mode=request.fast_mode,
        attached_skills=skills,
        created_at_ms=user_at,
    )
    reply_at = max(now_epoch_ms(), user_at)
    assistant_message = ConsoleChatMessage(
        message_id=f"msg-{uuid4().hex}",
        role="assistant",
        content=reply,
        model_id=request.model_id,
        effect=request.effect,
        fast_mode=request.fast_mode,
        attached_skills=skills,
        created_at_ms=reply_at,
    )
    stage_chat_message_row(session=session, request=request, message=user_message)
    stage_chat_message_row(session=session, request=request, message=assistant_message)
    turn_id = f"turn-{uuid4().hex[:16]}"
    session.add(
        ChatTurnReceiptORM(
            turn_id=turn_id,
            thread_id=request.thread_id,
            workspace_id=request.workspace_id,
            execution_status=execution_status.value,
            error_code=error_code.value if error_code is not None else None,
            created_at_ms=reply_at,
        )
    )
    await session.commit()
    result = ConsoleChatResponse(
        thread_id=request.thread_id,
        turn_id=turn_id,
        reply=reply,
        model_id=request.model_id,
        provider=request.provider,
        effect=request.effect,
        fast_mode=request.fast_mode,
        execution_status=execution_status,
        error_code=error_code,
        reasoning_summary=reasoning_summary,
        events=list(events),
        latency_ms=max(0, latency_ms),
        created_at_ms=reply_at,
        messages=[*prior, user_message, assistant_message][-ConsoleChatBudgetEnum.HISTORY_LIMIT :],
    )
    return result


async def persist_chat_failure(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    error_code: ConsoleChatErrorCodeEnum,
    execution_status: ConsoleChatExecutionStatusEnum,
    started: float,
    events: tuple[ConsoleChatEvent, ...] = (),
    reasoning_summary: str | None = None,
    raw_error_code: str | None = None,
    runner_unreachable_url: str | None = None,
) -> ConsoleChatResponse:
    """Build and persist an actionable failure response using the configured CLI timeout.

    Args:
        session: Open async console database session.
        request: Current validated chat request.
        error_code: Classified CLI failure category.
        execution_status: unavailable or failed status.
        started: perf_counter start timestamp for latency reporting.
        events: Emitted CLI event metadata when available.
        reasoning_summary: Explicit CLI summary when available.
        raw_error_code: Optional Runner uppercase error code for specialized diagnostics.
        runner_unreachable_url: Runner origin when the failure was due to unreachable Runner.
    Return:
        Persisted ConsoleChatResponse carrying the formatted error reply.
    """
    result = await persist_chat_result(
        session=session,
        request=request,
        reply=build_chat_error_reply(
            request=request,
            error_code=error_code,
            timeout_seconds=active_chat_timeout_seconds(),
            raw_error_code=raw_error_code,
            runner_unreachable_url=runner_unreachable_url,
        ),
        execution_status=execution_status,
        latency_ms=int((time.perf_counter() - started) * 1000),
        events=events,
        reasoning_summary=reasoning_summary,
        error_code=error_code,
    )
    return result


async def persist_runner_outcome(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    runner_result: RunnerChatResult,
    timeout_seconds: float | None,
    runner_unreachable_url: str | None = None,
) -> ConsoleChatResponse:
    """Persist a completed or failed RunnerChatResult into thread history.

    Args:
        session: Open async console database session.
        request: Validated console chat request.
        runner_result: Decoded outcome from Runner POST /v1/runs or SSE final frame.
        timeout_seconds: Active per-turn CLI timeout for diagnostic formatting.
        runner_unreachable_url: Set when Runner itself could not be reached.
    Return:
        Persisted ConsoleChatResponse with updated thread messages.
    """
    completed_reply = runner_result.reply
    if (
        runner_result.execution_status == ConsoleChatExecutionStatusEnum.COMPLETED
        and completed_reply is not None
    ):
        success = await persist_chat_result(
            session=session,
            request=request,
            reply=completed_reply,
            execution_status=ConsoleChatExecutionStatusEnum.COMPLETED,
            latency_ms=runner_result.latency_ms,
            events=runner_result.events,
            reasoning_summary=runner_result.reasoning_summary,
        )
        return success

    fallback_error = (
        ConsoleChatErrorCodeEnum.CLI_OUTPUT_MISSING
        if runner_result.execution_status == ConsoleChatExecutionStatusEnum.COMPLETED
        else ConsoleChatErrorCodeEnum.CLI_FAILED
    )
    effective_error = runner_result.error_code or fallback_error
    effective_status = (
        ConsoleChatExecutionStatusEnum.UNAVAILABLE
        if runner_result.execution_status == ConsoleChatExecutionStatusEnum.UNAVAILABLE
        else ConsoleChatExecutionStatusEnum.FAILED
    )
    failure = await persist_chat_result(
        session=session,
        request=request,
        reply=build_chat_error_reply(
            request=request,
            error_code=effective_error,
            timeout_seconds=timeout_seconds,
            raw_error_code=runner_result.raw_error_code,
            runner_unreachable_url=runner_unreachable_url,
        ),
        execution_status=effective_status,
        latency_ms=runner_result.latency_ms,
        events=runner_result.events,
        reasoning_summary=runner_result.reasoning_summary,
        error_code=effective_error,
    )
    return failure


async def build_runner_turn_dispatch_context(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    run_id: str,
    workspace_cwd: Path | None,
    timeout_seconds: float | None,
    runner_effect: str | None = None,
) -> RunnerTurnDispatchContext:
    """Assemble Runner run payload plus optional pre-dispatch MCP reconciliation payload.

    Args:
        session: Open async console database session.
        request: Validated console chat request.
        run_id: Gateway-assigned run identifier.
        workspace_cwd: Pre-validated local project directory or None.
        timeout_seconds: Optional turn timeout in seconds.
        runner_effect: Optional translated native CLI runner effort token.
    Return:
        RunnerTurnDispatchContext carrying the run payload and optional CLI/MCP sync body.
    """
    await assert_cli_providers_enabled(
        session=session,
        providers=(request.provider.value,),
    )
    try:
        configured = await load_cli_paths(session=session)
    except OSError, SQLAlchemyError:
        configured: dict[str, str] = {}
    binary_override = configured.get(request.provider.value)
    prior = await load_chat_history(session=session, thread_id=request.thread_id)
    base_prompt = build_cli_prompt(prior=prior, request=request)
    skill_prompt = prepend_skill_context(
        prompt=base_prompt,
        attached_skills=request.attached_skills,
        workspace_root=workspace_cwd,
    )
    prompt = bound_cli_prompt_budget(prompt=skill_prompt)
    mcp_profile_hash, mcp_mount_policy, runner_sync_body = await resolve_chat_runner_mcp_mount(
        session=session,
        workspace_id=request.workspace_id,
        approval_mode=request.approval_mode,
        configured_cli_paths=configured,
    )
    run_payload = build_runner_run_payload(
        run_id=run_id,
        request=request,
        binary_override=binary_override,
        prompt=prompt,
        workspace_path=str(workspace_cwd) if workspace_cwd is not None else None,
        timeout_seconds=timeout_seconds,
        runner_effect=runner_effect,
        mcp_profile_hash=mcp_profile_hash,
        mcp_mount_policy=mcp_mount_policy,
    )
    result = RunnerTurnDispatchContext(
        run_payload=run_payload,
        runner_sync_body=runner_sync_body,
    )
    return result


async def build_runner_turn_context(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    run_id: str,
    workspace_cwd: Path | None,
    timeout_seconds: float | None,
    runner_effect: str | None = None,
) -> RunnerRunRequestWireDict:
    """Assemble persisted binary override, prior thread history, skills, and Runner payload.

    Args:
        session: Open async console database session.
        request: Validated console chat request.
        run_id: Gateway-assigned run identifier.
        workspace_cwd: Pre-validated local project directory or None.
        timeout_seconds: Optional turn timeout in seconds.
        runner_effect: Optional translated native CLI runner effort token.
    Return:
        Closed RunnerRunRequestWireDict ready for POST /v1/runs or /v1/runs/stream.
    """
    dispatch_context = await build_runner_turn_dispatch_context(
        session=session,
        request=request,
        run_id=run_id,
        workspace_cwd=workspace_cwd,
        timeout_seconds=timeout_seconds,
        runner_effect=runner_effect,
    )
    result = dispatch_context.run_payload
    return result


async def reconcile_runner_mcp_config_if_needed(
    *,
    runner_calling: RunnerCalling,
    runner_sync_body: RunnerCliConfigWireDict | None,
) -> None:
    """Best-effort sync persisted MCP servers to Runner PUT /v1/cli/config before run dispatch.

    Args:
        runner_calling: Shared heterarchy-runner JSON caller.
        runner_sync_body: Pre-built CLI/MCP config body when active MCP servers exist, else None.
    Return:
        None.
    """
    if runner_sync_body is None:
        return
    try:
        await runner_calling.update_cli_config(body=validate_json_object(value=runner_sync_body))
    except BaseExcept:
        return


async def _invoke_runner_run(
    *,
    runner_calling: RunnerCalling,
    runner_url: str,
    payload: RunnerRunRequestWireDict,
    timeout_seconds: float | None,
    default_http_timeout_seconds: float,
    started: float,
) -> tuple[RunnerChatResult, str | None]:
    """Execute POST /v1/runs on heterarchy-runner and map transport/HTTP errors.

    Args:
        runner_calling: Shared Runner JSON caller.
        runner_url: Validated loopback Runner origin for unreachable diagnostics.
        payload: Serialized RunRequest payload.
        timeout_seconds: Optional turn timeout in seconds.
        default_http_timeout_seconds: Configured baseline HTTP client timeout.
        started: perf_counter start timestamp.
    Return:
        Tuple of (RunnerChatResult, unreachable_runner_url_or_None).
    """
    http_timeout = runner_http_timeout_seconds(
        turn_timeout_seconds=timeout_seconds,
        default_http_timeout_seconds=default_http_timeout_seconds,
    )
    try:
        exchange = await runner_calling.execute_run(
            body=validate_json_object(value=payload),
            timeout_seconds=http_timeout,
        )
    except BaseExcept as error:
        transport_failure = runner_transport_failure_result(
            run_id=payload["run_id"],
            error=error,
            runner_url=runner_url,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return transport_failure

    if not is_http_2xx_success(status_code=exchange.status_code):
        http_failure = (
            runner_http_failure_result(
                run_id=payload["run_id"],
                status_code=exchange.status_code,
                latency_ms=int((time.perf_counter() - started) * 1000),
            ),
            None,
        )
        return http_failure

    parsed = parse_runner_run_response(
        payload=exchange.payload,
        fallback_run_id=payload["run_id"],
        fallback_latency_ms=int((time.perf_counter() - started) * 1000),
    )
    success = (parsed, None)
    return success


async def run_chat_turn(
    *,
    session: AsyncSession,
    request: ConsoleChatRequest,
    runner_calling: RunnerCalling,
    runner_url: str,
    default_http_timeout_seconds: float = 10.0,
    orchestration_calling: OrchestrationCalling | None = None,
) -> ConsoleChatResponse:
    """Proxy one CLI chat turn through heterarchy-runner and persist its result.

    Args:
        session: Open async console database session.
        request: Validated chat request.
        runner_calling: Shared heterarchy-runner caller.
        runner_url: Configured Runner loopback origin.
        default_http_timeout_seconds: Configured baseline HTTP client timeout.
        orchestration_calling: Optional Orchestration caller for custom catalog effect translation.
    Return:
        ConsoleChatResponse with durable thread messages and Runner telemetry.
    """
    started = time.perf_counter()
    workspace_cwd = resolve_chat_working_directory(workspace_path=request.workspace_path)
    runner_effect = await resolve_runner_effect(
        effect=request.effect,
        orchestration_calling=orchestration_calling,
    )
    run_id = f"run-{uuid4().hex}"
    timeout_seconds = active_chat_timeout_seconds()
    dispatch_context = await build_runner_turn_dispatch_context(
        session=session,
        request=request,
        run_id=run_id,
        workspace_cwd=workspace_cwd,
        timeout_seconds=timeout_seconds,
        runner_effect=runner_effect,
    )
    await reconcile_runner_mcp_config_if_needed(
        runner_calling=runner_calling,
        runner_sync_body=dispatch_context.runner_sync_body,
    )
    runner_result, unreachable_url = await _invoke_runner_run(
        runner_calling=runner_calling,
        runner_url=runner_url,
        payload=dispatch_context.run_payload,
        timeout_seconds=timeout_seconds,
        default_http_timeout_seconds=default_http_timeout_seconds,
        started=started,
    )
    result = await persist_runner_outcome(
        session=session,
        request=request,
        runner_result=runner_result,
        timeout_seconds=timeout_seconds,
        runner_unreachable_url=unreachable_url,
    )
    return result


async def run_chat_turn_with_database(
    *,
    database: ConsoleDatabase,
    request: ConsoleChatRequest,
    runner_calling: RunnerCalling,
    runner_url: str,
    default_http_timeout_seconds: float = 10.0,
    orchestration_calling: OrchestrationCalling | None = None,
) -> ConsoleChatResponse:
    """Proxy one CLI chat turn using short-lived DB sessions around Runner I/O.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        request: Validated chat request.
        runner_calling: Shared heterarchy-runner caller.
        runner_url: Configured Runner loopback origin.
        default_http_timeout_seconds: Configured baseline HTTP client timeout.
        orchestration_calling: Optional Orchestration caller for custom catalog effect translation.
    Return:
        ConsoleChatResponse with durable thread messages and Runner telemetry.
    """
    started = time.perf_counter()
    workspace_cwd = resolve_chat_working_directory(workspace_path=request.workspace_path)
    runner_effect = await resolve_runner_effect(
        effect=request.effect,
        orchestration_calling=orchestration_calling,
    )
    run_id = f"run-{uuid4().hex}"
    timeout_seconds = active_chat_timeout_seconds()
    await database.ensure_schema()
    async with database.create_session() as read_session:
        dispatch_context = await build_runner_turn_dispatch_context(
            session=read_session,
            request=request,
            run_id=run_id,
            workspace_cwd=workspace_cwd,
            timeout_seconds=timeout_seconds,
            runner_effect=runner_effect,
        )
    await reconcile_runner_mcp_config_if_needed(
        runner_calling=runner_calling,
        runner_sync_body=dispatch_context.runner_sync_body,
    )
    runner_result, unreachable_url = await _invoke_runner_run(
        runner_calling=runner_calling,
        runner_url=runner_url,
        payload=dispatch_context.run_payload,
        timeout_seconds=timeout_seconds,
        default_http_timeout_seconds=default_http_timeout_seconds,
        started=started,
    )
    async with database.create_session() as write_session:
        result = await persist_runner_outcome(
            session=write_session,
            request=request,
            runner_result=runner_result,
            timeout_seconds=timeout_seconds,
            runner_unreachable_url=unreachable_url,
        )
    return result


def _require_chat_session(*, session: AsyncSession | None, operation: str) -> AsyncSession:
    """Require an open AsyncSession for session-backed chat operations.

    Args:
        session: Optional async console database session.
        operation: Human-readable action name for error diagnostics.
    Return:
        Validated AsyncSession instance.
    """
    if session is None:
        raise RuntimeError(f"session is required to {operation}")
    return session


class ConsoleChatApplication:
    """Coordinate Runner-backed Codex and agy CLI turns and thread history persistence."""

    def __init__(
        self,
        *,
        session: AsyncSession | None = None,
        database: ConsoleDatabase | None = None,
        runner_calling: RunnerCalling | None = None,
        runner_url: str = "",
        default_http_timeout_seconds: float = 10.0,
        orchestration_calling: OrchestrationCalling | None = None,
    ) -> None:
        """Bind a DB owner or session and optional Runner/Orchestration upstream callers.

        Args:
            session: Optional request-scoped async console database session.
            database: Optional application-scoped ConsoleDatabase for short-lived turn sessions.
            runner_calling: Pooled heterarchy-runner caller used for POST /chat turns.
            runner_url: Validated loopback Runner origin for error reporting.
            default_http_timeout_seconds: Baseline Gateway HTTP client timeout.
            orchestration_calling: Optional Orchestration caller for custom effect resolution.
        Return:
            None.
        """
        self._session = session
        self._database = database
        self._runner_calling = runner_calling
        self._runner_url = runner_url
        self._default_http_timeout_seconds = default_http_timeout_seconds
        self._orchestration_calling = orchestration_calling

    async def run_turn(self, *, request: ConsoleChatRequest) -> ConsoleChatResponse:
        """Execute one CLI chat turn via heterarchy-runner and persist its messages.

        Args:
            request: Validated console chat request.
        Return:
            ConsoleChatResponse with persisted thread messages and CLI telemetry.
        """
        if self._runner_calling is None:
            raise RuntimeError("runner_calling is required to run console chat turns")
        if self._database is not None:
            result = await run_chat_turn_with_database(
                database=self._database,
                request=request,
                runner_calling=self._runner_calling,
                runner_url=self._runner_url,
                default_http_timeout_seconds=self._default_http_timeout_seconds,
                orchestration_calling=self._orchestration_calling,
            )
            return result
        session = _require_chat_session(session=self._session, operation="run console chat turns")
        result = await run_chat_turn(
            session=session,
            request=request,
            runner_calling=self._runner_calling,
            runner_url=self._runner_url,
            default_http_timeout_seconds=self._default_http_timeout_seconds,
            orchestration_calling=self._orchestration_calling,
        )
        return result

    async def read_history(self, *, thread_id: str) -> ConsoleChatHistoryResponse:
        """Load persisted chronological messages for one thread.

        Args:
            thread_id: Target chat thread identifier.
        Return:
            ConsoleChatHistoryResponse containing the thread messages.
        """
        session = _require_chat_session(
            session=self._session, operation="read console chat history"
        )
        messages = await load_chat_history(session=session, thread_id=thread_id)
        result = ConsoleChatHistoryResponse(thread_id=thread_id, messages=messages)
        return result

    async def delete_history(self, *, thread_id: str) -> ConsoleChatDeleteResponse:
        """Delete all persisted messages belonging to one chat thread.

        Args:
            thread_id: Target chat thread identifier.
        Return:
            ConsoleChatDeleteResponse reporting the deleted row count.
        """
        session = _require_chat_session(
            session=self._session, operation="delete console chat history"
        )
        deleted = await delete_chat_history(session=session, thread_id=thread_id)
        result = ConsoleChatDeleteResponse(thread_id=thread_id, deleted_messages=deleted)
        return result
