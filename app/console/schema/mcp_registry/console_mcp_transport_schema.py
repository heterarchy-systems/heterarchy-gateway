"""Discriminated transport specifications for pre-registered and discovered MCP servers."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.console.schema.mcp_registry.console_mcp_registry_validators import (
    validate_http_transport,
    validate_stdio_transport,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
)


class StdioMcpTransportSpec(StrictSchemaModel):
    """Discriminated stdio MCP server transport specification requiring non-blank command."""

    transport: Annotated[
        Literal["stdio"],
        Field(description="Stdio transport discriminator."),
    ]
    command: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_COMMAND_CHARS),
            description="Executable binary or wrapper command for stdio servers.",
        ),
    ]
    args: Annotated[
        list[Annotated[str, Field(max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARG_CHARS))]],
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARGS),
            description="Ordered stdio command arguments.",
        ),
    ]

    @model_validator(mode="after")
    def validate_stdio_fields(self) -> Self:
        """Enforce stdio command and argument hygiene invariants.

        Args:
            None.
        Return:
            Validated StdioMcpTransportSpec instance.
        """
        validate_stdio_transport(command=self.command, args=self.args, url=None)
        result = self
        return result


class StreamableHttpMcpTransportSpec(StrictSchemaModel):
    """Discriminated streamable_http MCP server transport specification requiring clean URL."""

    transport: Annotated[
        Literal["streamable_http"],
        Field(description="Streamable HTTP transport discriminator."),
    ]
    url: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_URL_CHARS),
            description="Streamable HTTP endpoint URL (https:// or loopback http://).",
        ),
    ]

    @model_validator(mode="after")
    def validate_http_fields(self) -> Self:
        """Enforce streamable_http endpoint scheme, loopback, and credential invariants.

        Args:
            None.
        Return:
            Validated StreamableHttpMcpTransportSpec instance.
        """
        validate_http_transport(command=None, args=[], url=self.url)
        result = self
        return result


type McpTransportSpec = Annotated[
    StdioMcpTransportSpec | StreamableHttpMcpTransportSpec,
    Field(discriminator="transport"),
]


def build_mcp_transport_spec(
    *,
    transport: McpRegistryTransportEnum,
    command: str | None,
    args: list[str],
    url: str | None,
) -> McpTransportSpec:
    """Validate flat wire transport fields into a closed McpTransportSpec union member.

    Args:
        transport: Closed MCP transport discriminator.
        command: Optional stdio command path (forbidden for streamable_http).
        args: Stdio arguments (must be empty for streamable_http).
        url: Optional Streamable HTTP endpoint URL (forbidden for stdio).
    Return:
        Validated StdioMcpTransportSpec or StreamableHttpMcpTransportSpec.
    """
    if transport == McpRegistryTransportEnum.STDIO:
        validate_stdio_transport(command=command, args=args, url=url)
        if command is None:
            raise ValueError("stdio MCP server requires a non-blank command")
        stdio_result: McpTransportSpec = StdioMcpTransportSpec(
            transport="stdio",
            command=command,
            args=args,
        )
        return stdio_result
    validate_http_transport(command=command, args=args, url=url)
    if url is None:
        raise ValueError("streamable_http MCP server requires an http:// or https:// url")
    http_result: McpTransportSpec = StreamableHttpMcpTransportSpec(
        transport="streamable_http",
        url=url,
    )
    return http_result
