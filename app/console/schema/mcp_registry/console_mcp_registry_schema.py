"""Strict schemas for R2 pre-registered unified MCP catalog and role-scope mounts."""

import re
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, JsonValue, model_validator

from app.console.schema.types.console_mcp_registry_types import (
    WireMcpAccessClass,
    WireMcpRegistryTransport,
    WireMcpRoleScopeTarget,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    FORBIDDEN_MCP_ENV_KEYS,
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
)
from app.shared.types.wire_scalar_types import (
    fill_optional_wire_keys,
    reject_control_chars,
    require_non_blank_str,
)

_SERVER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_KEY_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_LOOPBACK_MCP_HOSTS: tuple[str, ...] = ("127.0.0.1", "::1", "localhost")
_MAX_RUNNER_ARG_UTF8_BYTES = 1_024

type WireMcpServerSlug = Annotated[
    str,
    Field(
        min_length=1,
        max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVER_ID_CHARS),
        pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$",
    ),
]

_UPSERT_MCP_SERVER_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("displayName", None),
    ("command", None),
    ("args", []),
    ("url", None),
    ("envKeys", []),
    ("enabled", True),
    ("description", ""),
)
_RESOLVE_ROLE_MOUNT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("requestedServerIds", None),
)


def validate_mcp_server_id(*, server_id: str) -> str:
    """Validate canonical slug syntax for one pre-registered MCP server ID.

    Args:
        server_id: Candidate server identifier slug.
    Return:
        Validated server identifier slug.
    """
    cleaned = server_id.strip()
    if _SERVER_ID_PATTERN.fullmatch(cleaned) is None:
        raise ValueError(
            "MCP serverId must match ^[a-z0-9][a-z0-9_-]{0,63}$ (lowercase alphanumeric, '-', '_')"
        )
    return cleaned


def _validate_redacted_env_keys(*, env_keys: list[str]) -> None:
    """Ensure envKeys declare variable names only and never carry secret values.

    Args:
        env_keys: Candidate environment variable key names permitted for forwarding.
    Return:
        None.
    """
    seen: set[str] = set()
    for raw_key in env_keys:
        if "=" in raw_key:
            raise ValueError(
                "envKeys must contain environment variable names only without '=' or secret values"
            )
        if _ENV_KEY_PATTERN.fullmatch(raw_key) is None:
            raise ValueError(f"envKeys entry '{raw_key}' must match ^[A-Z_][A-Z0-9_]{{0,127}}$")
        if raw_key in FORBIDDEN_MCP_ENV_KEYS:
            raise ValueError(
                f"envKeys entry '{raw_key}' cannot override a protected environment variable"
            )
        if raw_key in seen:
            raise ValueError(f"Duplicate envKeys entry '{raw_key}'")
        seen.add(raw_key)


def _validate_stdio_transport(
    *,
    command: str | None,
    args: list[str],
    url: str | None,
) -> None:
    """Validate stdio transport requires clean command/args and forbids url.

    Args:
        command: Executable binary or command path.
        args: Ordered stdio command arguments.
        url: Must be None for stdio transport.
    Return:
        None.
    """
    if url is not None:
        raise ValueError("stdio MCP server must not specify url")
    if command is None:
        raise ValueError("stdio MCP server requires a non-blank command")
    cleaned_cmd = reject_control_chars(
        value=command, allow_newlines=False, label="mcpServer.command"
    ).strip()
    require_non_blank_str(value=cleaned_cmd, label="mcpServer.command")
    max_arg_chars = int(ConsoleMcpRegistryBudgetEnum.MAX_ARG_CHARS)
    for idx, arg in enumerate(args):
        reject_control_chars(value=arg, allow_newlines=False, label=f"mcpServer.args[{idx}]")
        if len(arg) > max_arg_chars or len(arg.encode("utf-8")) > _MAX_RUNNER_ARG_UTF8_BYTES:
            raise ValueError(
                f"mcpServer.args[{idx}] exceeds bounded length of {max_arg_chars} characters"
            )


def _validate_http_transport(
    *,
    command: str | None,
    args: list[str],
    url: str | None,
) -> None:
    """Validate streamable_http transport requires clean HTTPS or loopback HTTP url without secrets.

    Args:
        command: Must be None for streamable_http transport.
        args: Must be empty for streamable_http transport.
        url: Upstream Streamable HTTP endpoint URL.
    Return:
        None.
    """
    if command is not None or args:
        raise ValueError("streamable_http MCP server must not specify command or args")
    if url is None:
        raise ValueError("streamable_http MCP server requires an http:// or https:// url")
    reject_control_chars(value=url, allow_newlines=False, label="mcpServer.url")
    if any(ch.isspace() for ch in url) or '"' in url or "'" in url:
        raise ValueError("streamable_http MCP server url must not contain whitespace or quotes")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError(
            "streamable_http MCP server url must use lowercase http:// (loopback) or https://"
        )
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
            "streamable_http MCP server url must have a valid authority without embedded credentials"
        )
    if parsed.scheme == "http" and parsed.hostname not in _LOOPBACK_MCP_HOSTS:
        raise ValueError(
            "streamable_http plaintext http:// url is restricted to loopback hosts "
            "(127.0.0.1, ::1, localhost)"
        )


def _validate_mcp_server_payload(
    *,
    server_id: str,
    display_name: str | None,
    transport: McpRegistryTransportEnum,
    command: str | None,
    args: list[str],
    url: str | None,
    env_keys: list[str],
    description: str,
) -> None:
    """Run full transport, env-key redaction, and control-character checks on MCP server payload.

    Args:
        server_id: Canonical MCP server slug.
        display_name: Optional human display name.
        transport: Closed transport mode (stdio or streamable_http).
        command: Executable command when stdio.
        args: Command arguments when stdio.
        url: Endpoint URL when streamable_http.
        env_keys: Permitted environment variable names (keys only).
        description: Optional summary text.
    Return:
        None.
    """
    validate_mcp_server_id(server_id=server_id)
    if display_name is not None:
        cleaned_name = reject_control_chars(
            value=display_name, allow_newlines=False, label="mcpServer.displayName"
        ).strip()
        require_non_blank_str(value=cleaned_name, label="mcpServer.displayName")
    reject_control_chars(value=description, allow_newlines=False, label="mcpServer.description")
    _validate_redacted_env_keys(env_keys=env_keys)
    if transport == McpRegistryTransportEnum.STDIO:
        _validate_stdio_transport(command=command, args=args, url=url)
    else:
        _validate_http_transport(command=command, args=args, url=url)


class UpsertMcpRegistryServerRequest(StrictSchemaModel):
    """Register or update one pre-registered unified MCP server without storing secrets."""

    server_id: Annotated[
        WireMcpServerSlug,
        Field(
            alias="serverId",
            description="Canonical lowercase server identifier slug.",
        ),
    ]
    display_name: Annotated[
        str | None,
        Field(
            alias="displayName",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_DISPLAY_NAME_CHARS),
            description="Optional display title (defaults to serverId).",
        ),
    ]
    transport: Annotated[
        WireMcpRegistryTransport,
        Field(description="Transport mode: stdio or streamable_http."),
    ]
    command: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_COMMAND_CHARS),
            description="Executable binary or wrapper command for stdio servers.",
        ),
    ]
    args: Annotated[
        list[Annotated[str, Field(max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARG_CHARS))]],
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ARGS),
            description="Command arguments for stdio servers.",
        ),
    ]
    url: Annotated[
        str | None,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_URL_CHARS),
            description="Streamable HTTP endpoint URL.",
        ),
    ]
    env_keys: Annotated[
        list[str],
        Field(
            alias="envKeys",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_ENV_KEYS),
            description="Redacted allowlist of environment variable names only (no secret values).",
        ),
    ]
    access_class: Annotated[
        WireMcpAccessClass,
        Field(
            alias="accessClass",
            description="Risk classification: read_only or write_capable.",
        ),
    ]
    enabled: Annotated[bool, Field(description="Whether server is active for eligible mounts.")]
    description: Annotated[
        str,
        Field(
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_DESCRIPTION_CHARS),
            description="Short description of provided tools.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional MCP server registration keys.

        Args:
            value: Unvalidated MCP server upsert JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_UPSERT_MCP_SERVER_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_server_config(self) -> Self:
        """Validate transport consistency, envKeys redaction, and control character hygiene.

        Args:
            None.
        Return:
            Validated UpsertMcpRegistryServerRequest instance.
        """
        _validate_mcp_server_payload(
            server_id=self.server_id,
            display_name=self.display_name,
            transport=McpRegistryTransportEnum(self.transport),
            command=self.command,
            args=self.args,
            url=self.url,
            env_keys=self.env_keys,
            description=self.description,
        )
        result = self
        return result


class ConsoleMcpServerItem(StrictSchemaModel):
    """Canonical redacted projection of one pre-registered MCP server."""

    server_id: Annotated[str, Field(alias="serverId")]
    display_name: Annotated[str, Field(alias="displayName")]
    transport: Annotated[WireMcpRegistryTransport, Field(description="stdio or streamable_http.")]
    command: Annotated[str | None, Field(description="Stdio executable command or null.")]
    args: Annotated[list[str], Field(description="Stdio arguments (empty for streamable_http).")]
    url: Annotated[str | None, Field(description="Streamable HTTP URL or null.")]
    env_keys: Annotated[
        list[str],
        Field(
            alias="envKeys", description="Redacted env variable keys only (secret values omitted)."
        ),
    ]
    access_class: Annotated[
        WireMcpAccessClass,
        Field(alias="accessClass", description="read_only or write_capable."),
    ]
    enabled: Annotated[bool, Field(description="Whether enabled in the unified catalog.")]
    description: Annotated[str, Field(description="Server capability description.")]
    updated_at_ms: Annotated[int, Field(alias="updatedAtMs", ge=0)]


class ConsoleMcpRegistryResponse(StrictSchemaModel):
    """Complete pre-registered unified MCP catalog ordered deterministically by serverId."""

    servers: Annotated[
        list[ConsoleMcpServerItem],
        Field(description="Registered unified MCP catalog servers with redacted envKeys."),
    ]
    catalog_profile_hash: Annotated[
        str,
        Field(
            alias="catalogProfileHash",
            description="Deterministic SHA-256 fingerprint of enabled catalog servers.",
        ),
    ]


class ResolveMcpRoleMountRequest(StrictSchemaModel):
    """Request role-scoped MCP mount resolution enforcing read-only access boundaries."""

    role: Annotated[
        WireMcpRoleScopeTarget,
        Field(description="Target execution role (chat or DAG 6-role handle)."),
    ]
    requested_server_ids: Annotated[
        list[WireMcpServerSlug] | None,
        Field(
            alias="requestedServerIds",
            max_length=int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS),
            description="Optional explicit subset; read-only roles reject write_capable requests.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply None when optional requestedServerIds list is omitted.

        Args:
            value: Unvalidated role-mount resolution JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_RESOLVE_ROLE_MOUNT_OPTIONAL_KEYS)
        return result


class ResolveMcpRoleMountResponse(StrictSchemaModel):
    """Role-filtered MCP mount set safe for heterarchy-runner warm profile injection."""

    role: Annotated[WireMcpRoleScopeTarget, Field(description="Evaluated target role.")]
    read_only_enforced: Annotated[
        bool,
        Field(
            alias="readOnlyEnforced",
            description="True when role requires read_only MCP servers exclusively.",
        ),
    ]
    mounted_servers: Annotated[
        list[ConsoleMcpServerItem],
        Field(alias="mountedServers", description="Enabled MCP servers permitted for this role."),
    ]
    excluded_server_ids: Annotated[
        list[str],
        Field(
            alias="excludedServerIds",
            description="Disabled or write_capable server IDs excluded for this role.",
        ),
    ]
    mcp_profile_hash: Annotated[
        str,
        Field(
            alias="mcpProfileHash",
            description="Deterministic profile digest compatible with Runner mcp_profile_hash.",
        ),
    ]
