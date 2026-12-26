"""Shared Runner request builders, response parsers, and error mappers for Console BFF."""

from __future__ import annotations

from uuid import UUID

import httpx
from fastapi import status

from app.console.application.inner_dto.console_chat_dto import RunnerChatResult
from app.console.application.inner_dto.types.console_wire_types import (
    RunnerMcpMountPolicyWireDict,
    RunnerRunEnvContextWireDict,
    RunnerRunRequestWireDict,
)
from app.console.schema.chat.console_chat_schema import ConsoleChatEvent, ConsoleChatRequest
from app.console.schema.common.console_mcp_receipt_schema import (
    MountedMcpExecutionSummarySchema,
    MountedMcpReceiptItemSchema,
    RunMcpExecutionReceiptSchema,
)
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    bounded_optional_str,
    optional_non_empty_str,
    optional_strict_int,
)
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatBudgetEnum,
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import McpAccessClassEnum
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.http_types import is_http_busy_status

_RUNNER_ERROR_CODE_MAP: dict[str, ConsoleChatErrorCodeEnum] = {
    "CLI_BUSY": ConsoleChatErrorCodeEnum.CLI_BUSY,
    "CLI_NOT_FOUND": ConsoleChatErrorCodeEnum.CLI_NOT_FOUND,
    "CLI_AUTH_REQUIRED": ConsoleChatErrorCodeEnum.CLI_AUTH_REQUIRED,
    "CLI_ROUTE_UNAVAILABLE": ConsoleChatErrorCodeEnum.CLI_ROUTE_UNAVAILABLE,
    "CLI_TIMEOUT": ConsoleChatErrorCodeEnum.CLI_TIMEOUT,
    "CLI_OUTPUT_LIMIT": ConsoleChatErrorCodeEnum.CLI_OUTPUT_LIMIT,
    "CLI_OUTPUT_MISSING": ConsoleChatErrorCodeEnum.CLI_OUTPUT_MISSING,
    "CLI_CANCELLED": ConsoleChatErrorCodeEnum.CLI_FAILED,
    "CLI_INVALID_WORKSPACE": ConsoleChatErrorCodeEnum.CLI_FAILED,
    "CLI_FAILED": ConsoleChatErrorCodeEnum.CLI_FAILED,
}

_RUNNER_EXECUTION_STATUS_MAP: dict[str, ConsoleChatExecutionStatusEnum] = {
    ConsoleChatExecutionStatusEnum.COMPLETED.value: ConsoleChatExecutionStatusEnum.COMPLETED,
    ConsoleChatExecutionStatusEnum.UNAVAILABLE.value: ConsoleChatExecutionStatusEnum.UNAVAILABLE,
    ConsoleChatExecutionStatusEnum.FAILED.value: ConsoleChatExecutionStatusEnum.FAILED,
}

_CLI_ERROR_LABELS: dict[ConsoleCliProviderEnum, str] = {
    ConsoleCliProviderEnum.CODEX: "Codex CLI",
    ConsoleCliProviderEnum.AGY: "agy CLI",
    ConsoleCliProviderEnum.CLAUDE: "Claude Code CLI",
}

_RUNNER_ACCESS_CLASS_VALUES: tuple[str, ...] = tuple(member.value for member in McpAccessClassEnum)
_DEFAULT_BLOCKING_HTTP_TIMEOUT_SECONDS = 2700.0


def parse_runner_error_envelope(*, payload: JsonValue) -> tuple[str | None, str | None]:
    """Decode Runner ErrorEnvelope ``{code, message}`` safely from an arbitrary JSON payload.

    Args:
        payload: Decoded JSON response payload from heterarchy-runner.
    Return:
        Tuple ``(error_code, message)`` with trimmed non-empty strings or None.
    """
    obj = as_json_object(value=payload)
    if obj is None:
        empty: tuple[str | None, str | None] = (None, None)
        return empty
    code = optional_non_empty_str(value=obj.get("code"))
    message = optional_non_empty_str(value=obj.get("message"))
    result = (code.upper() if code is not None else None, message)
    return result


def _parse_tool_name_list(*, raw: JsonValue, max_items: int) -> list[str]:
    """Parse an optional JSON array of MCP tool names into a bounded deduplicated list.

    Args:
        raw: Raw JSON value for ``available_tools`` or ``tools_called`` (may be omitted/None).
        max_items: Maximum number of distinct tool names to retain.
    Return:
        Ordered list of trimmed bounded tool names, or empty list when absent or malformed.
    """
    arr = as_json_array(value=raw)
    if arr is None:
        empty: list[str] = []
        return empty
    seen: set[str] = set()
    names: list[str] = []
    for tool_item in arr[:max_items]:
        tool_name = bounded_optional_str(value=tool_item, limit=160)
        if tool_name is not None and tool_name not in seen:
            seen.add(tool_name)
            names.append(tool_name)
    return names


def _parse_mounted_mcp_item(*, entry: JsonValue) -> MountedMcpReceiptItemSchema | None:
    """Validate one MountedMcpReceiptItem JSON object emitted on Runner `started` events.

    Args:
        entry: Raw JSON array item from ``CliRunStartedEvent.mounted_mcp_servers``.
    Return:
        Validated MountedMcpReceiptItemSchema or None for malformed entries.
    """
    obj = as_json_object(value=entry)
    if obj is None:
        return None
    server_id = bounded_optional_str(value=obj.get("server_id"), limit=128)
    transport = bounded_optional_str(value=obj.get("transport"), limit=64)
    raw_access = optional_non_empty_str(value=obj.get("access_class"))
    if server_id is None or transport is None or raw_access not in _RUNNER_ACCESS_CLASS_VALUES:
        return None
    raw_tools_count = optional_strict_int(value=obj.get("tools_count"))
    available_tools = _parse_tool_name_list(raw=obj.get("available_tools"), max_items=128)
    tools_count = (
        max(0, raw_tools_count)
        if raw_tools_count is not None
        else (len(available_tools) if available_tools else None)
    )
    item = MountedMcpReceiptItemSchema(
        server_id=server_id,
        transport=transport,
        access_class=McpAccessClassEnum(raw_access),
        read_only_tools=obj.get("read_only_tools") is True,
        bridged=obj.get("bridged") is True,
        warm_running=obj.get("warm_running") is True,
        initialized=obj.get("initialized") is True,
        tools_count=tools_count,
        available_tools=available_tools,
        last_error=bounded_optional_str(value=obj.get("last_error"), limit=400),
    )
    return item


def parse_mounted_mcp_receipt_items(*, raw: JsonValue) -> list[MountedMcpReceiptItemSchema]:
    """Parse Runner ``CliRunStartedEvent.mounted_mcp_servers`` into strict receipt items.

    Args:
        raw: Raw JSON value for ``mounted_mcp_servers`` (may be omitted/None).
    Return:
        Ordered bounded list of validated MountedMcpReceiptItemSchema entries.
    """
    arr = as_json_array(value=raw)
    if arr is None:
        empty: list[MountedMcpReceiptItemSchema] = []
        return empty
    items: list[MountedMcpReceiptItemSchema] = []
    for entry in arr[:64]:
        parsed = _parse_mounted_mcp_item(entry=entry)
        if parsed is not None:
            items.append(parsed)
    return items


def _parse_mounted_mcp_summary(*, entry: JsonValue) -> MountedMcpExecutionSummarySchema | None:
    """Validate one MountedMcpExecutionSummary entry inside Runner ``mcp_receipt.servers``.

    Args:
        entry: Raw JSON object describing one server's verified execution counts.
    Return:
        Validated MountedMcpExecutionSummarySchema or None when malformed.
    """
    base = _parse_mounted_mcp_item(entry=entry)
    obj = as_json_object(value=entry)
    if base is None or obj is None:
        return None
    ok_raw = optional_strict_int(value=obj.get("tool_calls_ok"))
    failed_raw = optional_strict_int(value=obj.get("tool_calls_failed"))
    tools_called = _parse_tool_name_list(raw=obj.get("tools_called"), max_items=64)
    summary = MountedMcpExecutionSummarySchema(
        server_id=base.server_id,
        transport=base.transport,
        access_class=McpAccessClassEnum(base.access_class),
        read_only_tools=base.read_only_tools,
        bridged=base.bridged,
        warm_running=base.warm_running,
        initialized=base.initialized,
        tools_count=base.tools_count,
        available_tools=list(base.available_tools),
        last_error=base.last_error,
        tool_calls_ok=max(0, ok_raw) if ok_raw is not None else 0,
        tool_calls_failed=max(0, failed_raw) if failed_raw is not None else 0,
        tools_called=tools_called,
    )
    return summary


def parse_run_mcp_execution_receipt(*, raw: JsonValue) -> RunMcpExecutionReceiptSchema | None:
    """Parse Runner ``CliRunResponse.mcp_receipt`` into a strict RunMcpExecutionReceiptSchema.

    Args:
        raw: Raw JSON value for ``mcp_receipt`` (may be None/omitted).
    Return:
        Validated RunMcpExecutionReceiptSchema or None when absent or malformed.
    """
    obj = as_json_object(value=raw)
    if obj is None:
        return None
    servers_raw = as_json_array(value=obj.get("servers"))
    if servers_raw is None:
        return None
    summaries: list[MountedMcpExecutionSummarySchema] = []
    for entry in servers_raw[:64]:
        parsed = _parse_mounted_mcp_summary(entry=entry)
        if parsed is not None:
            summaries.append(parsed)
    receipt = RunMcpExecutionReceiptSchema(servers=summaries)
    return receipt


def parse_optional_workspace_uuid_str(*, workspace_id: str | None) -> str | None:
    """Parse an optional Console workspace_id into canonical lowercase non-nil UUID or None.

    Args:
        workspace_id: Raw workspace identifier from ConsoleChatRequest.
    Return:
        Canonical lowercase non-nil UUID string when valid, else None.
    """
    if workspace_id is None:
        return None
    cleaned = workspace_id.strip()
    if not cleaned:
        return None
    try:
        parsed = UUID(cleaned)
    except ValueError:
        return None
    if parsed.int == 0:
        return None
    canonical = str(parsed)
    return canonical


def build_runner_run_payload(
    *,
    run_id: str,
    request: ConsoleChatRequest,
    binary_override: str | None,
    prompt: str,
    workspace_path: str | None,
    timeout_seconds: float | None,
    mcp_mount_policy: RunnerMcpMountPolicyWireDict,
    runner_effect: str | None = None,
    mcp_profile_hash: str | None = None,
) -> RunnerRunRequestWireDict:
    """Build a strict heterarchy-runner RunRequest payload from a validated chat turn.

    Args:
        run_id: Gateway-generated unique run identifier used for execution and cancellation.
        request: Validated console chat request.
        binary_override: Optional user-registered binary path stored in HubMetaORM.
        prompt: Skill-enriched and budget-bounded prompt string.
        workspace_path: Verified local directory path or None.
        timeout_seconds: Optional turn timeout in seconds.
        mcp_mount_policy: Explicit per-run MCP mount server_ids and read-only enforcement.
        runner_effect: Optional translated native CLI runner effort token overriding
            ``request.effect`` when a custom catalog effect key is selected.
        mcp_profile_hash: Optional workspace/role MCP profile hash isolating warm sessions.
    Return:
        Closed RunnerRunRequestWireDict matching Runner POST /v1/runs schema.
    """
    timeout_ms = max(1, int(timeout_seconds * 1000)) if timeout_seconds is not None else None
    image_paths_wire: list[JsonValue] = list(request.image_paths)
    effective_runner_effect = runner_effect if runner_effect is not None else request.effect
    canonical_workspace_id = parse_optional_workspace_uuid_str(workspace_id=request.workspace_id)
    result = RunnerRunRequestWireDict(
        run_id=run_id,
        provider=request.provider.value,
        binary_override=binary_override,
        model_id=request.model_id,
        effect=effective_runner_effect,
        workspace_path=workspace_path,
        approval_mode=request.approval_mode.value,
        enable_web_search=request.enable_web_search,
        prompt=prompt,
        timeout_ms=timeout_ms,
        image_paths=image_paths_wire,
        mcp_mount_policy=mcp_mount_policy,
    )
    if canonical_workspace_id is not None:
        result["env_context"] = RunnerRunEnvContextWireDict(workspace_id=canonical_workspace_id)
    if mcp_profile_hash is not None:
        result["mcp_profile_hash"] = mcp_profile_hash
    return result


def runner_http_timeout_seconds(
    *,
    turn_timeout_seconds: float | None,
    default_http_timeout_seconds: float,
) -> float:
    """Compute the HTTP exchange timeout for a blocking POST /v1/runs call.

    Args:
        turn_timeout_seconds: Optional per-turn CLI deadline in seconds.
        default_http_timeout_seconds: Configured baseline Gateway HTTP timeout.
    Return:
        Bounded HTTP client timeout covering the Runner turn plus IPC headroom.
    """
    if turn_timeout_seconds is not None:
        result = max(turn_timeout_seconds + 5.0, default_http_timeout_seconds)
        return result
    result = max(_DEFAULT_BLOCKING_HTTP_TIMEOUT_SECONDS, default_http_timeout_seconds)
    return result


def _parse_single_event(*, item: JsonValue, fallback_seq: int) -> ConsoleChatEvent | None:
    """Validate one Runner CliRunEvent entry into ConsoleChatEvent.

    Args:
        item: Raw decoded JSON value from Runner events array.
        fallback_seq: One-based fallback sequence when field is absent.
    Return:
        Validated ConsoleChatEvent or None for malformed entries.
    """
    obj = as_json_object(value=item)
    if obj is None:
        return None
    raw_seq = optional_strict_int(value=obj.get("sequence"))
    sequence = raw_seq if raw_seq is not None else fallback_seq
    event_type = bounded_optional_str(value=obj.get("event_type"), limit=120) or "event"
    result = ConsoleChatEvent(
        sequence=max(1, sequence),
        event_type=event_type,
        item_type=bounded_optional_str(value=obj.get("item_type"), limit=120),
        status=bounded_optional_str(value=obj.get("status"), limit=80),
    )
    return result


def _parse_runner_events(*, raw_events: JsonValue) -> tuple[ConsoleChatEvent, ...]:
    """Convert Runner event list into bounded ConsoleChatEvent tuple.

    Args:
        raw_events: Raw JSON value for CliRunResponse.events.
    Return:
        Tuple of validated ConsoleChatEvent items capped at CHAT_MAX_EVENTS.
    """
    events = as_json_array(value=raw_events)
    if events is None:
        empty: tuple[ConsoleChatEvent, ...] = ()
        return empty
    limit = int(ConsoleChatBudgetEnum.CHAT_MAX_EVENTS)
    collected: list[ConsoleChatEvent] = []
    for idx, entry in enumerate(events[:limit], start=1):
        parsed = _parse_single_event(item=entry, fallback_seq=idx)
        if parsed is not None:
            collected.append(parsed)
    result = tuple(collected)
    return result


def map_runner_error_code(
    *,
    raw_error_code: JsonValue,
) -> tuple[ConsoleChatErrorCodeEnum | None, str | None]:
    """Translate Runner uppercase error code to the public Gateway error vocabulary.

    Args:
        raw_error_code: Runner CliRunResponse.error_code JSON value.
    Return:
        Tuple of (Gateway ConsoleChatErrorCodeEnum or None, normalized raw uppercase code).
    """
    cleaned = optional_non_empty_str(value=raw_error_code)
    if cleaned is None:
        empty: tuple[ConsoleChatErrorCodeEnum | None, str | None] = (None, None)
        return empty
    normalized = cleaned.upper()
    mapped = _RUNNER_ERROR_CODE_MAP.get(normalized, ConsoleChatErrorCodeEnum.CLI_FAILED)
    result = (mapped, normalized)
    return result


def parse_runner_run_response(
    *,
    payload: JsonValue,
    fallback_run_id: str,
    fallback_latency_ms: int,
) -> RunnerChatResult:
    """Parse and validate a Runner CliRunResponse JSON object.

    Args:
        payload: Decoded JSON payload from POST /v1/runs or SSE final frame.
        fallback_run_id: Request run_id used if payload omits it.
        fallback_latency_ms: Measured gateway elapsed time fallback.
    Return:
        Structured RunnerChatResult ready for persistence.
    """
    obj: JsonObject | None = as_json_object(value=payload)
    if obj is None:
        fallback_result = RunnerChatResult(
            run_id=fallback_run_id,
            execution_status=ConsoleChatExecutionStatusEnum.FAILED,
            error_code=ConsoleChatErrorCodeEnum.CLI_FAILED,
            raw_error_code="CLI_FAILED",
            reply=None,
            reasoning_summary=None,
            events=(),
            diagnostic="Invalid CliRunResponse payload from heterarchy-runner",
            latency_ms=max(0, fallback_latency_ms),
            mcp_receipt=None,
        )
        return fallback_result
    raw_status = optional_non_empty_str(value=obj.get("execution_status"))
    execution_status = (
        _RUNNER_EXECUTION_STATUS_MAP.get(raw_status, ConsoleChatExecutionStatusEnum.FAILED)
        if raw_status is not None
        else ConsoleChatExecutionStatusEnum.FAILED
    )
    error_code, raw_error_code = map_runner_error_code(raw_error_code=obj.get("error_code"))
    raw_latency = optional_strict_int(value=obj.get("latency_ms"))
    latency_ms = max(0, raw_latency) if raw_latency is not None else max(0, fallback_latency_ms)
    run_id = optional_non_empty_str(value=obj.get("run_id")) or fallback_run_id
    result = RunnerChatResult(
        run_id=run_id,
        execution_status=execution_status,
        error_code=error_code,
        raw_error_code=raw_error_code,
        reply=bounded_optional_str(
            value=obj.get("reply"),
            limit=int(ConsoleChatBudgetEnum.CHAT_REPLY_LIMIT_CHARS),
        ),
        reasoning_summary=bounded_optional_str(
            value=obj.get("reasoning_summary"),
            limit=int(ConsoleChatBudgetEnum.CHAT_SUMMARY_LIMIT_CHARS),
        ),
        events=_parse_runner_events(raw_events=obj.get("events")),
        diagnostic=optional_non_empty_str(value=obj.get("diagnostic")),
        latency_ms=latency_ms,
        mcp_receipt=parse_run_mcp_execution_receipt(raw=obj.get("mcp_receipt")),
    )
    return result


def runner_http_error_outcome(
    *,
    status_code: int,
) -> tuple[ConsoleChatErrorCodeEnum, ConsoleChatExecutionStatusEnum]:
    """Map a non-2xx Runner HTTP response status into Gateway chat error status metadata.

    Args:
        status_code: HTTP status code returned by Runner.
    Return:
        Tuple of (error_code, execution_status).
    """
    if is_http_busy_status(status_code=status_code):
        busy_outcome = (
            ConsoleChatErrorCodeEnum.CLI_BUSY,
            ConsoleChatExecutionStatusEnum.UNAVAILABLE,
        )
        return busy_outcome
    failed_outcome = (
        ConsoleChatErrorCodeEnum.CLI_FAILED,
        ConsoleChatExecutionStatusEnum.FAILED,
    )
    return failed_outcome


def runner_http_failure_result(
    *,
    run_id: str,
    status_code: int,
    latency_ms: int,
) -> RunnerChatResult:
    """Build a failed RunnerChatResult for a non-2xx Runner HTTP status code.

    Args:
        run_id: Gateway-generated run identifier.
        status_code: Non-2xx HTTP status code returned by Runner.
        latency_ms: Elapsed milliseconds before failure.
    Return:
        RunnerChatResult capturing busy or failed HTTP status metadata.
    """
    error_code, execution_status = runner_http_error_outcome(status_code=status_code)
    result = RunnerChatResult(
        run_id=run_id,
        execution_status=execution_status,
        error_code=error_code,
        raw_error_code=error_code.name,
        reply=None,
        reasoning_summary=None,
        events=(),
        diagnostic=f"Runner returned HTTP {status_code}",
        latency_ms=max(0, latency_ms),
        mcp_receipt=None,
    )
    return result


def runner_transport_error_outcome(
    *,
    error: BaseExcept | httpx.HTTPError,
    runner_url: str,
) -> tuple[ConsoleChatErrorCodeEnum, ConsoleChatExecutionStatusEnum, str | None]:
    """Map an upstream Runner transport or timeout failure into Gateway chat status metadata.

    Args:
        error: Raised BaseExcept from RunnerCalling or httpx transport error from SSE stream open.
        runner_url: Configured Runner daemon origin for diagnostic messages.
    Return:
        Tuple of (error_code, execution_status, unreachable_runner_url).
    """
    is_timeout = isinstance(error, httpx.TimeoutException) or (
        isinstance(error, BaseExcept) and error.status_code == status.HTTP_504_GATEWAY_TIMEOUT
    )
    if is_timeout:
        result = (
            ConsoleChatErrorCodeEnum.CLI_TIMEOUT,
            ConsoleChatExecutionStatusEnum.FAILED,
            None,
        )
        return result
    result = (
        ConsoleChatErrorCodeEnum.CLI_NOT_FOUND,
        ConsoleChatExecutionStatusEnum.UNAVAILABLE,
        runner_url,
    )
    return result


def runner_transport_failure_result(
    *,
    run_id: str,
    error: BaseExcept,
    runner_url: str,
    latency_ms: int,
) -> tuple[RunnerChatResult, str | None]:
    """Build a failed RunnerChatResult and optional unreachable URL from a BaseExcept failure.

    Args:
        run_id: Gateway-generated run identifier.
        error: Raised BaseExcept from RunnerCalling.
        runner_url: Configured Runner daemon origin.
        latency_ms: Elapsed milliseconds before failure.
    Return:
        Tuple of (RunnerChatResult, unreachable_runner_url_or_None).
    """
    error_code, execution_status, unreachable_url = runner_transport_error_outcome(
        error=error,
        runner_url=runner_url,
    )
    result = (
        RunnerChatResult(
            run_id=run_id,
            execution_status=execution_status,
            error_code=error_code,
            raw_error_code=error_code.name,
            reply=None,
            reasoning_summary=None,
            events=(),
            diagnostic=error.message,
            latency_ms=max(0, latency_ms),
            mcp_receipt=None,
        ),
        unreachable_url,
    )
    return result


def build_chat_error_reply(
    *,
    request: ConsoleChatRequest,
    error_code: ConsoleChatErrorCodeEnum,
    timeout_seconds: float | None,
    raw_error_code: str | None = None,
    runner_unreachable_url: str | None = None,
) -> str:
    """Build an honest actionable failure message without leaking raw CLI stderr secrets.

    Args:
        request: Current validated console chat request.
        error_code: Mapped Gateway error code.
        timeout_seconds: Optional configured CLI timeout in seconds.
        raw_error_code: Optional Runner uppercase error code for specialized messages.
        runner_unreachable_url: Configured Runner origin when Runner could not be reached.
    Return:
        User-facing actionable failure text referencing Settings → CLI 연결.
    """
    cli_name = _CLI_ERROR_LABELS.get(request.provider, request.provider.value)
    guidance = "Settings → CLI 연결"
    if runner_unreachable_url is not None:
        result = (
            f"heterarchy-runner 데몬({runner_unreachable_url})에 연결할 수 없어 {cli_name}를 "
            f"실행하지 못했습니다. 로컬 Runner 데몬 상태와 {guidance} 설정을 확인한 뒤 다시 시도하세요."
        )
        return result
    specialized: dict[str, str] = {
        "CLI_CANCELLED": (
            f"{cli_name} execution was cancelled before completion. Check {guidance} and retry."
        ),
        "CLI_INVALID_WORKSPACE": (
            f"{cli_name} could not bind the selected workspace directory. "
            f"Verify the workspace path or check {guidance}, then retry."
        ),
    }
    if raw_error_code is not None and raw_error_code in specialized:
        result = specialized[raw_error_code]
        return result
    timeout_detail = (
        f"{cli_name} did not finish within {timeout_seconds:g} seconds. "
        if timeout_seconds is not None
        else f"{cli_name} timed out before finishing. "
    )
    messages_by_code: dict[ConsoleChatErrorCodeEnum, str] = {
        ConsoleChatErrorCodeEnum.CLI_NOT_FOUND: (
            f"{cli_name} was not found or its registered path is not executable. "
            f"Install it or register its executable under {guidance}, then retry."
        ),
        ConsoleChatErrorCodeEnum.CLI_AUTH_REQUIRED: (
            f"{cli_name} requires login. Sign in to the selected CLI, verify its path under "
            f"{guidance}, and retry."
        ),
        ConsoleChatErrorCodeEnum.CLI_ROUTE_UNAVAILABLE: (
            f"{cli_name} could not reach model route `{request.model_id}`. Check local network, "
            f"model access, CLI login, and the executable path under {guidance}."
        ),
        ConsoleChatErrorCodeEnum.CLI_TIMEOUT: (
            f"{timeout_detail}Check model route, network, and CLI login under {guidance}, then retry."
        ),
        ConsoleChatErrorCodeEnum.CLI_OUTPUT_LIMIT: (
            f"{cli_name} exceeded the bounded output limit and was stopped. Shorten the prompt "
            f"or check the selected model route under {guidance}."
        ),
        ConsoleChatErrorCodeEnum.CLI_OUTPUT_MISSING: (
            f"{cli_name} exited without an assistant response. Check the selected model route, "
            f"CLI login, and executable path under {guidance}, then retry."
        ),
        ConsoleChatErrorCodeEnum.CLI_BUSY: (
            "Both local CLI chat slots are busy. Retry when one current request has finished."
        ),
    }
    default_msg = (
        f"{cli_name} could not complete model route `{request.model_id}`. Check local network, "
        f"model access, CLI login, and the executable path under {guidance}, then retry."
    )
    result = messages_by_code.get(error_code, default_msg)
    return result
