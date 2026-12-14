"""Strict validation helpers for R2 unified MCP catalog registration and discovery."""

import re
from urllib.parse import urlsplit

from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    FORBIDDEN_MCP_ENV_KEYS,
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.types.wire_scalar_types import (
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)

SERVER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ENV_KEY_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_LOOPBACK_MCP_HOSTS: tuple[str, ...] = ("127.0.0.1", "::1", "localhost")
_MAX_RUNNER_ARG_UTF8_BYTES = 1_024


def validate_mcp_server_id(*, server_id: str) -> str:
    """Validate canonical slug syntax for one pre-registered MCP server ID.

    Args:
        server_id: Candidate server identifier slug.
    Return:
        Validated server identifier slug.
    """
    cleaned = server_id.strip()
    if SERVER_ID_PATTERN.fullmatch(cleaned) is None:
        raise ValueError(
            "MCP serverId must match ^[a-z0-9][a-z0-9_-]{0,63}$ (lowercase alphanumeric, '-', '_')"
        )
    return cleaned


def validate_redacted_env_keys(*, env_keys: list[str]) -> None:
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
        if ENV_KEY_PATTERN.fullmatch(raw_key) is None:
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


def normalize_mcp_workspace_ids(*, workspace_ids: list[str]) -> list[str]:
    """Validate and canonicalize workspace UUID bindings for an MCP server registration.

    Args:
        workspace_ids: Candidate workspace UUID strings supplied by caller.
    Return:
        Deduplicated list of lowercase canonical non-nil UUID strings.
    """
    seen: set[str] = set()
    normalized: list[str] = []
    for raw_ws_id in workspace_ids:
        cleaned = reject_control_chars(
            value=raw_ws_id, allow_newlines=False, label="mcpServer.workspaceIds[]"
        ).strip()
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=cleaned))
        canonical = str(parsed)
        if canonical in seen:
            raise ValueError(f"Duplicate workspaceIds entry '{canonical}'")
        seen.add(canonical)
        normalized.append(canonical)
    return normalized


def validate_mcp_server_payload(
    *,
    server_id: str,
    display_name: str | None,
    transport: McpRegistryTransportEnum,
    command: str | None,
    args: list[str],
    url: str | None,
    env_keys: list[str],
    scope: McpScopeEnum,
    workspace_ids: list[str],
    description: str,
) -> None:
    """Run transport, scope, env-key redaction, and control-character checks on MCP payload.

    Args:
        server_id: Canonical MCP server slug.
        display_name: Optional human display name.
        transport: Closed transport mode (stdio or streamable_http).
        command: Executable command when stdio.
        args: Command arguments when stdio.
        url: Endpoint URL when streamable_http.
        env_keys: Permitted environment variable names (keys only).
        scope: Closed applicability scope (global or workspace).
        workspace_ids: Canonical non-nil workspace UUIDs bound when scope is workspace.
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
    validate_redacted_env_keys(env_keys=env_keys)
    normalized_ws_ids = normalize_mcp_workspace_ids(workspace_ids=workspace_ids)
    if scope == McpScopeEnum.GLOBAL and normalized_ws_ids:
        raise ValueError("workspaceIds must be empty when scope is 'global'")
    if scope == McpScopeEnum.WORKSPACE and not normalized_ws_ids:
        raise ValueError(
            "workspaceIds must contain 1..=32 unique non-nil UUIDs when scope is 'workspace'"
        )
    if transport == McpRegistryTransportEnum.STDIO:
        _validate_stdio_transport(command=command, args=args, url=url)
    else:
        _validate_http_transport(command=command, args=args, url=url)
