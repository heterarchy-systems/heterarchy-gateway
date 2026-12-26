"""Strict schemas for verified per-run Runner MCP mount and execution receipts."""

from typing import Annotated

from pydantic import Field

from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import McpAccessClassEnum


class MountedMcpReceiptItemSchema(StrictSchemaModel):
    """Per-server mount receipt emitted on Runner SSE `started` events."""

    server_id: Annotated[str, Field(min_length=1, description="Canonical MCP server slug.")]
    transport: Annotated[
        str, Field(min_length=1, description="MCP transport mode (stdio or streamable_http).")
    ]
    access_class: Annotated[
        McpAccessClassEnum,
        Field(description="Closed MCP server capability class."),
    ]
    read_only_tools: Annotated[
        bool,
        Field(description="True when Runner enforced read-only tool filtering for this run."),
    ]
    bridged: Annotated[
        bool,
        Field(description="True when Runner proxied this server through RunnerMcpHub."),
    ]
    warm_running: Annotated[
        bool,
        Field(description="True when a warm bridged MCP process was running at mount time."),
    ]
    initialized: Annotated[
        bool,
        Field(description="True when MCP initialize handshake completed."),
    ]
    tools_count: Annotated[
        int | None,
        Field(ge=0, description="Observed MCP tool count when reported by Runner."),
    ]
    available_tools: Annotated[
        list[str],
        Field(description="Ordered distinct MCP tool names exposed by this server when known."),
    ]
    last_error: Annotated[
        str | None,
        Field(description="Latest sanitized MCP mount or bridge error when present."),
    ]


class MountedMcpExecutionSummarySchema(StrictSchemaModel):
    """Per-server verified mount and tool-call execution summary from Runner CliRunResponse."""

    server_id: Annotated[str, Field(min_length=1, description="Canonical MCP server slug.")]
    transport: Annotated[
        str, Field(min_length=1, description="MCP transport mode (stdio or streamable_http).")
    ]
    access_class: Annotated[
        McpAccessClassEnum,
        Field(description="Closed MCP server capability class."),
    ]
    read_only_tools: Annotated[
        bool,
        Field(description="True when Runner enforced read-only tool filtering for this run."),
    ]
    bridged: Annotated[
        bool,
        Field(description="True when Runner proxied this server through RunnerMcpHub."),
    ]
    warm_running: Annotated[
        bool,
        Field(description="True when a warm bridged MCP process was running."),
    ]
    initialized: Annotated[
        bool,
        Field(description="True when MCP initialize handshake completed."),
    ]
    tools_count: Annotated[
        int | None,
        Field(ge=0, description="Observed MCP tool count when reported by Runner."),
    ]
    available_tools: Annotated[
        list[str],
        Field(description="Ordered distinct MCP tool names exposed by this server when known."),
    ]
    last_error: Annotated[
        str | None,
        Field(description="Latest sanitized MCP error recorded during this run."),
    ]
    tool_calls_ok: Annotated[
        int,
        Field(ge=0, description="Count of succeeded MCP tool calls recorded by Runner."),
    ]
    tool_calls_failed: Annotated[
        int,
        Field(ge=0, description="Count of failed or denied MCP tool calls recorded by Runner."),
    ]
    tools_called: Annotated[
        list[str],
        Field(description="Ordered distinct MCP tool names invoked during this run."),
    ]


class RunMcpExecutionReceiptSchema(StrictSchemaModel):
    """Per-run verified MCP connection and tool-call execution receipt."""

    servers: Annotated[
        list[MountedMcpExecutionSummarySchema],
        Field(description="Ordered per-server verified MCP execution summaries."),
    ]
