"""Strict wire schema and transport validation for DAG-run launch MCP servers."""

from pathlib import Path
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, JsonValue, model_validator

from app.console.utils.runtime_settings_utils import is_under_forbidden_build_root
from app.orchestration.application.inner_dto.dag_run.dag_run_driver_inner_dto import (
    LaunchDagRunMcpServerDto,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunMcpAccessClass,
    DagRunMcpTransport,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpRegistryTransportEnum,
)
from app.shared.types.wire_scalar_types import (
    fill_optional_wire_keys,
    reject_control_chars,
    require_clean_absolute_path,
)

_MCP_SERVER_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("command", None),
    ("args", []),
    ("url", None),
    ("hasReadPin", False),
)


def _validate_stdio_mcp_server(
    *,
    command: str | None,
    args: list[str],
    url: str | None,
) -> None:
    """Validate stdio MCP server fields against Orchestration launch invariants.

    Args:
        command: Executable binary path.
        args: Ordered stdio command arguments.
        url: Must be None for stdio transport.
    Return:
        None.
    """
    if url is not None:
        raise ValueError("stdio DAG-run MCP server must not specify url")
    if command is None:
        raise ValueError("stdio DAG-run MCP server requires an absolute command path")
    cleaned_cmd = require_clean_absolute_path(value=command, label="mcpServer.command")
    if ".." in Path(cleaned_cmd).parts or is_under_forbidden_build_root(path=Path(cleaned_cmd)):
        raise ValueError("stdio DAG-run MCP server command must not target forbidden build roots")
    for idx, arg in enumerate(args):
        reject_control_chars(value=arg, allow_newlines=False, label=f"mcpServer.args[{idx}]")


def _validate_http_mcp_server(
    *,
    command: str | None,
    args: list[str],
    url: str | None,
) -> None:
    """Validate streamable_http MCP server fields against Orchestration launch invariants.

    Args:
        command: Must be None for streamable_http transport.
        args: Must be empty for streamable_http transport.
        url: Upstream Streamable HTTP endpoint URL.
    Return:
        None.
    """
    if command is not None or args:
        raise ValueError("streamable_http DAG-run MCP server must not specify command or args")
    if url is None:
        raise ValueError("streamable_http DAG-run MCP server requires an http:// or https:// url")
    reject_control_chars(value=url, allow_newlines=False, label="mcpServer.url")
    if any(ch.isspace() for ch in url) or '"' in url or "'" in url:
        raise ValueError("streamable_http DAG-run MCP server url must not contain whitespace")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("streamable_http DAG-run MCP server url must use http:// or https://")
    parsed = urlsplit(url)
    _ = parsed.port
    if (
        not parsed.netloc
        or parsed.hostname is None
        or "@" in parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(
            "streamable_http DAG-run MCP server url must have a valid host without credentials"
        )


def _validate_launch_mcp_server(
    *,
    transport: McpRegistryTransportEnum,
    command: str | None,
    args: list[str],
    url: str | None,
) -> None:
    """Dispatch strict transport-specific validation for a DAG-run launch MCP entry.

    Args:
        transport: Closed MCP transport enum.
        command: Optional stdio executable path.
        args: Ordered stdio arguments.
        url: Optional HTTP(S) URL.
    Return:
        None.
    """
    if transport == McpRegistryTransportEnum.STDIO:
        _validate_stdio_mcp_server(command=command, args=args, url=url)
        return
    _validate_http_mcp_server(command=command, args=args, url=url)


def require_unique_mcp_server_ids(
    *,
    servers: list[LaunchDagRunMcpServerSchema] | None,
) -> list[LaunchDagRunMcpServerSchema] | None:
    """Reject duplicate serverId entries within one DAG-run launch request.

    Args:
        servers: Optional validated MCP server list.
    Return:
        The unchanged server list or None.
    """
    if servers is None:
        return None
    ids = [server.server_id for server in servers]
    if len(set(ids)) != len(ids):
        raise ValueError("DAG-run mcpServers entries must have unique serverId values")
    result = servers
    return result


class LaunchDagRunMcpServerSchema(StrictSchemaModel):
    """One validated R2 MCP server entry forwarded on autonomous DAG-run launch."""

    server_id: Annotated[
        str,
        Field(
            alias="serverId",
            min_length=1,
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVER_ID_CHARS),
            pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$",
            description="Canonical lowercase MCP server identifier slug.",
        ),
    ]
    transport: Annotated[
        DagRunMcpTransport,
        Field(description="Closed MCP transport mode: stdio or streamable_http."),
    ]
    command: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_COMMAND_CHARS),
            description="Absolute executable path for stdio MCP servers.",
        ),
    ]
    args: Annotated[
        list[Annotated[str, Field(max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARG_CHARS))]],
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARGS),
            description="Ordered CLI arguments for stdio MCP servers.",
        ),
    ]
    url: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_URL_CHARS),
            description="Streamable HTTP endpoint URL for streamable_http MCP servers.",
        ),
    ]
    access_class: Annotated[
        DagRunMcpAccessClass,
        Field(
            alias="accessClass",
            description="Closed capability class: read_only or write_capable.",
        ),
    ]
    has_read_pin: Annotated[
        bool,
        Field(
            alias="hasReadPin",
            description=(
                "True when a bridged (non-HTTPS) server carries at least one reviewed READ pin."
            ),
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults when optional MCP server fields are omitted or null.

        Args:
            value: Unvalidated DAG-run MCP server JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        normalized = fill_optional_wire_keys(value=value, defaults=_MCP_SERVER_OPTIONAL_KEYS)
        if isinstance(normalized, dict) and normalized.get("args") is None:
            empty_args: list[JsonValue] = []
            normalized["args"] = empty_args
        result = normalized
        return result

    @model_validator(mode="after")
    def validate_transport_contract(self) -> Self:
        """Enforce stdio vs streamable_http field invariants matching Orchestration.

        Args:
            None.
        Return:
            Validated LaunchDagRunMcpServerSchema instance.
        """
        _validate_launch_mcp_server(
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
        )
        result = self
        return result

    def to_inner_dto(self) -> LaunchDagRunMcpServerDto:
        """Convert the validated MCP server schema into an immutable launch DTO.

        Args:
            None.
        Return:
            Immutable LaunchDagRunMcpServerDto.
        """
        transport = McpRegistryTransportEnum(self.transport)
        cleaned_command = (
            self.command.strip()
            if transport == McpRegistryTransportEnum.STDIO and self.command is not None
            else None
        )
        cleaned_url = (
            self.url.strip()
            if transport == McpRegistryTransportEnum.STREAMABLE_HTTP and self.url is not None
            else None
        )
        result = LaunchDagRunMcpServerDto(
            server_id=self.server_id,
            transport=transport,
            command=cleaned_command,
            args=tuple(self.args) if transport == McpRegistryTransportEnum.STDIO else (),
            url=cleaned_url,
            access_class=McpAccessClassEnum(self.access_class),
            has_read_pin=self.has_read_pin,
        )
        return result
