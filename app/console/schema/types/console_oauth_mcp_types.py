"""Feature-owned type aliases for Streamable HTTP MCP tool execution."""

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.types.base_types import JsonValue

type ToolArguments = dict[str, JsonValue]
type ToolRunner = Callable[[ToolArguments, AsyncSession, OrchestrationCalling], Awaitable[str]]
