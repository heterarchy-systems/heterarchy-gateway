"""Internal immutable DTOs for Console live status and Runner-backed CLI chat turns."""

from dataclasses import dataclass

from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerRunRequestWireDict,
)
from app.console.schema.chat.console_chat_schema import ConsoleChatEvent
from app.console.schema.common.console_mcp_receipt_schema import RunMcpExecutionReceiptSchema
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsoleLiveStatus:
    """Live Heterarchy counts used by MCP status tools."""

    teams_count: int
    leader_names: tuple[str, ...]
    open_elections_count: int
    open_proposals_count: int
    schedules_count: int
    enabled_schedules_count: int
    skill_package_ids: tuple[str, ...]
    broker_mode: str
    broker_address: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RunnerChatResult:
    """Validated CLI turn outcome decoded from heterarchy-runner CliRunResponse."""

    run_id: str
    execution_status: ConsoleChatExecutionStatusEnum
    error_code: ConsoleChatErrorCodeEnum | None
    raw_error_code: str | None
    reply: str | None
    reasoning_summary: str | None
    events: tuple[ConsoleChatEvent, ...]
    diagnostic: str | None
    latency_ms: int
    mcp_receipt: RunMcpExecutionReceiptSchema | None


@dataclass(frozen=True, slots=True, kw_only=True)
class RunnerTurnDispatchContext:
    """Assembled Runner run payload paired with optional pre-dispatch MCP sync body."""

    run_payload: RunnerRunRequestWireDict
    runner_sync_body: RunnerCliConfigWireDict | None
