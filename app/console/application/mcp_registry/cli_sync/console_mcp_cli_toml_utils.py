"""Line-aware TOML section upsert and removal utilities for Codex ~/.codex/config.toml."""

import json
import re
import tomllib

from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.console.utils.json_field_utils import as_json_array, as_json_object, optional_non_empty_str
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpRegistryTransportEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue

_TOML_BARE_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_EXCESS_BLANK_LINES_PATTERN = re.compile(r"\n{3,}")


def _format_toml_key(*, key: str) -> str:
    """Format a single TOML key as bare when safe, otherwise as a basic quoted string.

    Args:
        key: Raw TOML table or field key string.
    Return:
        Valid TOML key representation.
    """
    if _TOML_BARE_KEY_PATTERN.fullmatch(key) is not None:
        return key
    encoded = json.dumps(key, ensure_ascii=False)
    return encoded


def _format_toml_value(*, value: JsonValue) -> str | None:
    """Serialize one JSON-compatible scalar, list, or inline table into valid TOML syntax.

    Args:
        value: JSON-compatible value preserved from TOML or catalog registration.
    Return:
        Valid TOML literal string, or None when ``value`` cannot be represented in TOML.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        rendered_items: list[str] = []
        for item in value:
            rendered = _format_toml_value(value=item)
            if rendered is not None:
                rendered_items.append(rendered)
        return "[" + ", ".join(rendered_items) + "]"
    if isinstance(value, dict):
        rendered_pairs: list[str] = []
        for key, item in value.items():
            rendered = _format_toml_value(value=item)
            if rendered is not None:
                rendered_pairs.append(f"{_format_toml_key(key=key)} = {rendered}")
        return "{ " + ", ".join(rendered_pairs) + " }" if rendered_pairs else "{}"
    return None


def _advance_toml_scan_state(
    *,
    line: str,
    multiline_quote: str | None,
    bracket_depth: int,
) -> tuple[str | None, int]:
    """Track TOML multiline string and bracket nesting state across a single source line.

    Args:
        line: One source line without trailing newline.
        multiline_quote: Active triple-quote delimiter (``'\"\"\"'`` or ``\"'''\"``) or None.
        bracket_depth: Current open ``[``/``{`` nesting depth outside strings.
    Return:
        Updated ``(multiline_quote, bracket_depth)`` tuple after scanning ``line``.
    """
    idx = 0
    length = len(line)
    active_quote = multiline_quote
    depth = bracket_depth
    while idx < length:
        if active_quote is not None:
            if active_quote == '"""' and line[idx] == "\\":
                idx += 2
                continue
            if line.startswith(active_quote, idx):
                active_quote = None
                idx += 3
                continue
            idx += 1
            continue
        ch = line[idx]
        if ch == "#":
            break
        if line.startswith('"""', idx):
            active_quote = '"""'
            idx += 3
            continue
        if line.startswith("'''", idx):
            active_quote = "'''"
            idx += 3
            continue
        if ch == '"':
            idx += 1
            while idx < length:
                if line[idx] == "\\":
                    idx += 2
                    continue
                if line[idx] == '"':
                    idx += 1
                    break
                idx += 1
            continue
        if ch == "'":
            idx += 1
            while idx < length and line[idx] != "'":
                idx += 1
            idx += 1
            continue
        if ch in ("[", "{"):
            depth += 1
        elif ch in ("]", "}"):
            depth = max(0, depth - 1)
        idx += 1
    result = (active_quote, depth)
    return result


def _extract_singleton_key_path(*, node: JsonValue) -> tuple[str, ...]:
    """Walk a freshly parsed single-header TOML document to extract its full table key path.

    Args:
        node: Parsed TOML document or nested mapping/list value.
    Return:
        Ordered tuple of key segments representing the header path.
    """
    segments: list[str] = []
    current: JsonValue = node
    while True:
        if isinstance(current, list) and len(current) == 1:
            current = current[0]
            continue
        if isinstance(current, dict) and len(current) == 1:
            key = next(iter(current))
            segments.append(key)
            current = current[key]
            continue
        break
    return tuple(segments)


def _parse_toml_header_path(*, stripped_line: str) -> tuple[str, ...] | None:
    """Parse one top-level TOML table or array-of-tables header line into key segments.

    Args:
        stripped_line: Trimmed candidate line beginning with ``[``.
    Return:
        Header key path tuple when valid TOML header, else None.
    """
    if not stripped_line.startswith("["):
        return None
    try:
        parsed = tomllib.loads(f"{stripped_line}\n")
    except tomllib.TOMLDecodeError:
        return None
    path = _extract_singleton_key_path(node=parsed)
    return path if path else None


def _assignment_targets_server(
    *,
    stripped_line: str,
    current_section: tuple[str, ...],
    server_id: str,
) -> bool:
    """Check whether a non-header assignment line defines ``mcp_servers.<server_id>`` directly.

    Args:
        stripped_line: Trimmed candidate TOML key-value line.
        current_section: Currently active TOML table key path.
        server_id: Target canonical MCP server identifier slug.
    Return:
        True when this assignment targets ``mcp_servers.<server_id>`` directly.
    """
    if "=" not in stripped_line or stripped_line.startswith("#"):
        return False
    lhs, _, _ = stripped_line.partition("=")
    if not lhs.strip():
        return False
    try:
        parsed = tomllib.loads(f"{lhs} = 1\n")
    except tomllib.TOMLDecodeError:
        return False
    key_path = _extract_singleton_key_path(node=parsed)
    if not key_path:
        return False
    full_path = (*current_section, *key_path)
    result = len(full_path) >= 2 and full_path[0] == "mcp_servers" and full_path[1] == server_id
    return result


def _strip_codex_server_lines(*, existing_text: str, server_id: str) -> str:
    """Remove all TOML tables, subtables, and direct entries owned by ``server_id``.

    Args:
        existing_text: Valid existing TOML text from ``~/.codex/config.toml``.
        server_id: Canonical MCP server identifier slug to strip.
    Return:
        Remaining TOML text preserving unrelated sections and comments.
    """
    kept_lines: list[str] = []
    multiline_quote: str | None = None
    bracket_depth = 0
    current_section: tuple[str, ...] = ()
    skipping_section = False
    skipping_assignment = False

    for raw_line in existing_text.splitlines():
        at_top_level = multiline_quote is None and bracket_depth == 0
        stripped = raw_line.strip()
        if at_top_level and skipping_assignment:
            skipping_assignment = False

        if at_top_level and stripped.startswith("["):
            header_path = _parse_toml_header_path(stripped_line=stripped)
            if header_path is not None:
                current_section = header_path
                skipping_section = (
                    len(header_path) >= 2
                    and header_path[0] == "mcp_servers"
                    and header_path[1] == server_id
                )
                if not skipping_section:
                    kept_lines.append(raw_line)
                continue

        if (
            at_top_level
            and not skipping_section
            and _assignment_targets_server(
                stripped_line=stripped,
                current_section=current_section,
                server_id=server_id,
            )
        ):
            skipping_assignment = True

        multiline_quote, bracket_depth = _advance_toml_scan_state(
            line=raw_line,
            multiline_quote=multiline_quote,
            bracket_depth=bracket_depth,
        )
        if not skipping_section and not skipping_assignment:
            kept_lines.append(raw_line)

    joined = "\n".join(kept_lines)
    collapsed = _EXCESS_BLANK_LINES_PATTERN.sub("\n\n", joined).strip()
    result = f"{collapsed}\n" if collapsed else ""
    return result


def _parse_existing_codex_toml(*, existing_text: str) -> JsonObject:
    """Parse existing Codex config.toml strictly, rejecting malformed TOML before mutation.

    Args:
        existing_text: Existing UTF-8 content read from ``~/.codex/config.toml``.
    Return:
        Decoded top-level TOML dictionary, or empty dictionary for blank content.
    """
    if not existing_text.strip():
        return {}
    try:
        parsed = tomllib.loads(existing_text)
    except tomllib.TOMLDecodeError as error:
        raise console_bad_request_error(
            message=f"Existing Codex config.toml is not valid TOML: {error}"
        ) from error
    result = as_json_object(value=parsed)
    return result if result is not None else {}


def _validate_candidate_toml(*, candidate_text: str) -> JsonObject:
    """Validate candidate Codex config.toml text via ``tomllib.loads`` before persisting.

    Args:
        candidate_text: Proposed complete UTF-8 TOML file content.
    Return:
        Decoded top-level TOML dictionary proving structural validity.
    """
    try:
        parsed = tomllib.loads(candidate_text)
    except tomllib.TOMLDecodeError as error:
        raise console_bad_request_error(
            message=f"Generated Codex config.toml failed TOML validation: {error}"
        ) from error
    result = as_json_object(value=parsed)
    return result if result is not None else {}


def _render_codex_subtable(
    *,
    server_id: str,
    subtable_name: str,
    mapping: JsonObject,
) -> list[str]:
    """Render one preserved nested TOML table (``env`` or ``http_headers``) for Codex.

    Args:
        server_id: Canonical MCP server identifier slug.
        subtable_name: Nested TOML subtable key name (``env`` or ``http_headers``).
        mapping: Preserved key-value dictionary from prior Codex configuration.
    Return:
        Formatted TOML lines representing the subtable.
    """
    rendered_entries: list[str] = []
    for key, raw_val in mapping.items():
        formatted_val = _format_toml_value(value=raw_val)
        if formatted_val is not None:
            rendered_entries.append(f"{_format_toml_key(key=key)} = {formatted_val}")
    if not rendered_entries:
        return [f"{subtable_name} = {{}}"]
    return ["", f"[mcp_servers.{server_id}.{subtable_name}]", *rendered_entries]


def _render_codex_server_block(
    *,
    server: ConsoleMcpServerItem,
    prior_entry: JsonObject | None,
) -> str:
    """Render a fresh ``[mcp_servers.<id>]`` TOML block preserving operator secret/header keys.

    Args:
        server: Persisted ConsoleMcpServerItem being connected to Codex CLI.
        prior_entry: Prior parsed ``mcp_servers[server_id]`` mapping if present.
    Return:
        Complete formatted TOML block string ending with a newline.
    """
    lines: list[str] = [f"[mcp_servers.{server.server_id}]"]
    if (
        server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and server.url is not None
    ):
        url_literal = _format_toml_value(value=server.url)
        if url_literal is None:
            raise console_bad_request_error(message="MCP server URL cannot be serialized to TOML")
        lines.append(f"url = {url_literal}")
    elif server.command is not None:
        cmd_literal = _format_toml_value(value=server.command)
        args_literal = _format_toml_value(value=list(server.args))
        if cmd_literal is None or args_literal is None:
            raise console_bad_request_error(
                message="MCP stdio command or args cannot be serialized to TOML"
            )
        lines.append(f"command = {cmd_literal}")
        lines.append(f"args = {args_literal}")
    else:
        raise console_bad_request_error(
            message=f"MCP server '{server.server_id}' has no valid transport target for Codex"
        )

    prior_bearer = (
        optional_non_empty_str(value=prior_entry.get("bearer_token_env_var"))
        if prior_entry is not None
        else None
    )
    prior_env_vars_raw = (
        as_json_array(value=prior_entry.get("env_vars")) if prior_entry is not None else None
    )
    prior_env_vars: list[str] | None = (
        [item for item in prior_env_vars_raw if isinstance(item, str)]
        if prior_env_vars_raw is not None
        else None
    )
    prior_headers = (
        as_json_object(value=prior_entry.get("http_headers")) if prior_entry is not None else None
    )
    prior_env = as_json_object(value=prior_entry.get("env")) if prior_entry is not None else None

    if prior_bearer is not None:
        bearer_literal = _format_toml_value(value=prior_bearer)
        if bearer_literal is not None:
            lines.append(f"bearer_token_env_var = {bearer_literal}")

    effective_env_vars: list[str] | None = prior_env_vars
    if (
        effective_env_vars is None
        and server.transport == McpRegistryTransportEnum.STDIO.value
        and server.env_keys
    ):
        effective_env_vars = list(server.env_keys)
    if effective_env_vars is not None:
        env_vars_literal = _format_toml_value(value=list(effective_env_vars))
        if env_vars_literal is not None:
            lines.append(f"env_vars = {env_vars_literal}")

    if prior_headers is not None:
        lines.extend(
            _render_codex_subtable(
                server_id=server.server_id,
                subtable_name="http_headers",
                mapping=prior_headers,
            )
        )
    if prior_env is not None:
        lines.extend(
            _render_codex_subtable(
                server_id=server.server_id,
                subtable_name="env",
                mapping=prior_env,
            )
        )
    result = "\n".join(lines) + "\n"
    return result


def upsert_codex_mcp_server_section(
    *,
    existing_text: str,
    server: ConsoleMcpServerItem,
) -> str:
    """Safely upsert ``[mcp_servers.<id>]`` in Codex config.toml preserving unrelated content.

    Args:
        existing_text: Existing UTF-8 content from ``~/.codex/config.toml`` (may be empty).
        server: Registered ConsoleMcpServerItem to synchronize into Codex.
    Return:
        TOML-validated replacement text ready for atomic private persistence.
    """
    existing_doc = _parse_existing_codex_toml(existing_text=existing_text)
    existing_mcp = as_json_object(value=existing_doc.get("mcp_servers"))
    prior_entry = (
        as_json_object(value=existing_mcp.get(server.server_id))
        if existing_mcp is not None
        else None
    )
    cleaned = _strip_codex_server_lines(existing_text=existing_text, server_id=server.server_id)
    block = _render_codex_server_block(server=server, prior_entry=prior_entry)
    candidate = f"{cleaned.rstrip()}\n\n{block}" if cleaned.strip() else block
    validated = _validate_candidate_toml(candidate_text=candidate)
    validated_mcp = as_json_object(value=validated.get("mcp_servers"))
    if validated_mcp is None or server.server_id not in validated_mcp:
        raise console_bad_request_error(
            message=f"Generated Codex config.toml omitted [mcp_servers.{server.server_id}]"
        )
    return candidate


def remove_codex_mcp_server_section(*, existing_text: str, server_id: str) -> str:
    """Safely remove ``[mcp_servers.<id>]`` and nested subtables from Codex config.toml.

    Args:
        existing_text: Existing UTF-8 content from ``~/.codex/config.toml``.
        server_id: Canonical MCP server identifier slug to remove.
    Return:
        TOML-validated replacement text with unrelated sections and comments preserved.
    """
    _parse_existing_codex_toml(existing_text=existing_text)
    candidate = _strip_codex_server_lines(existing_text=existing_text, server_id=server_id)
    validated = _validate_candidate_toml(candidate_text=candidate)
    validated_mcp = as_json_object(value=validated.get("mcp_servers"))
    if validated_mcp is not None and server_id in validated_mcp:
        raise console_bad_request_error(
            message=f"Failed to remove [mcp_servers.{server_id}] cleanly from Codex config.toml"
        )
    return candidate
