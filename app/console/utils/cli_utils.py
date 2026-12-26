"""CLI executable file validation, sync note helpers, and local request trust checks."""

import ipaddress
import os
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from fastapi import Request

from app.console.exceptions.console_exceptions import console_forbidden_error
from app.console.schema.cli.console_cli_schema import CliSettingsResponse, CliToolStatus
from app.console.utils.runtime_settings_utils import (
    effective_forbidden_build_roots,
    is_under_forbidden_build_root,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.utils.file_safety import is_regular_non_symlink_file

META_KEY_PREFIX: Final[str] = "cli_path:"
CLI_ENABLED_META_KEY_PREFIX: Final[str] = "cli.enabled."
_MACHO_ELF_MAGICS: Final[tuple[bytes, ...]] = (
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\x7fELF",
)

CLI_BINARY_NAMES: Final[dict[str, tuple[str, ...]]] = {
    ConsoleCliProviderEnum.CODEX.value: ("codex",),
    ConsoleCliProviderEnum.AGY.value: ("agy", "antigravity"),
    ConsoleCliProviderEnum.CLAUDE.value: ("claude",),
}
CLI_DISPLAY_NAMES: Final[dict[str, str]] = {
    ConsoleCliProviderEnum.CODEX.value: "Codex CLI",
    ConsoleCliProviderEnum.AGY.value: "Antigravity CLI (agy)",
    ConsoleCliProviderEnum.CLAUDE.value: "Claude Code CLI (claude)",
}
CLI_JSON_MODES: Final[dict[str, str]] = {
    ConsoleCliProviderEnum.CODEX.value: (
        "codex exec --json (JSONL 이벤트 스트림으로 추론 과정 수신)"
    ),
    ConsoleCliProviderEnum.AGY.value: (
        "agy --output-format stream-json "
        "--print=<prompt> "
        "(init / step_update[thinking·plan·agent_response] / result 이벤트)"
    ),
    ConsoleCliProviderEnum.CLAUDE.value: (
        "claude -p --output-format stream-json --verbose "
        "(system / assistant / rate_limit_event / result)"
    ),
}


_FORWARDED_REQUEST_HEADERS: Final[tuple[str, ...]] = (
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
    "cf-connecting-ip",
    "true-client-ip",
    "x-original-host",
    "via",
)
_LOOPBACK_HOST_NAMES: Final[tuple[str, ...]] = ("localhost", "127.0.0.1", "::1")
_ASGI_TEST_TRANSPORT_PORT: Final[int] = 123


def is_in_process_test_peer(*, request: Request) -> bool:
    """Detect ASGI in-process test transports (Starlette ``testclient`` and HTTPX ``127.0.0.1:123``).

    Required because Starlette ``TestClient`` and HTTPX ``ASGITransport`` send synthetic client
    tuples paired with ``Host: testserver`` rather than real loopback sockets.

    Args:
        request: Incoming FastAPI request.
    Return:
        True for in-process ASGI test transports, else False.
    """
    if request.client is None:
        return False
    peer_host = request.client.host
    if peer_host == "testclient":
        return True
    result = peer_host == "127.0.0.1" and request.client.port == _ASGI_TEST_TRANSPORT_PORT
    return result


def is_loopback_peer_request(*, request: Request) -> bool:
    """Report whether the immediate TCP peer is a local loopback address or in-process test client.

    Args:
        request: Incoming FastAPI request.
    Return:
        True when the direct peer IP is loopback or an in-process test transport.
    """
    if is_in_process_test_peer(request=request):
        return True
    peer_host = request.client.host if request.client is not None else ""
    try:
        is_loopback = ipaddress.ip_address(peer_host).is_loopback
    except ValueError:
        is_loopback = False
    return is_loopback


def request_has_forwarded_headers(*, request: Request) -> bool:
    """Report whether the request carries any reverse-proxy or tunnel forwarding header.

    Args:
        request: Incoming FastAPI request.
    Return:
        True when any recognized forwarding header is non-empty.
    """
    result = any(request.headers.get(header) for header in _FORWARDED_REQUEST_HEADERS)
    return result


def is_direct_local_request(*, request: Request) -> bool:
    """Report whether the request is a direct non-forwarded loopback call to a local Host.

    Args:
        request: Incoming FastAPI request.
    Return:
        True only for direct loopback/test peers with a local Host header and zero proxy headers.
    """
    if not is_loopback_peer_request(request=request):
        return False
    if request_has_forwarded_headers(request=request):
        return False
    raw_host_header = request.headers.get("host")
    host = (
        urlsplit(f"//{raw_host_header}").hostname
        if raw_host_header is not None
        else request.url.hostname
    )
    if host is None:
        return False
    lowered_host = host.lower()
    if lowered_host in _LOOPBACK_HOST_NAMES:
        return True
    result = lowered_host == "testserver" and is_in_process_test_peer(request=request)
    return result


def is_trusted_local_origin(*, request: Request) -> bool:
    """Report whether the browser Origin header (when present) is a local loopback origin.

    Args:
        request: Incoming FastAPI request.
    Return:
        True when Origin is absent or targets http(s) on localhost, 127.0.0.1, or ::1.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        return False
    origin_parts = urlsplit(origin)
    result = (
        origin_parts.scheme in {"http", "https"}
        and origin_parts.hostname is not None
        and origin_parts.hostname.lower() in _LOOPBACK_HOST_NAMES
    )
    return result


def ensure_local_cli_chat_request(request: Request) -> None:
    """Allow local Console and CLI routes only from direct non-forwarded loopback origins.

    Args:
        request: Incoming Console, Diagnostics, or CLI request.
    Return:
        None when the direct local request is trusted.
    Raises:
        HTTPException: Request is remote, forwarded, or targets a non-local origin.
    """
    if request_has_forwarded_headers(request=request):
        raise console_forbidden_error(
            message="Forwarded requests cannot invoke a locally authenticated CLI."
        )
    if not is_direct_local_request(request=request) or not is_trusted_local_origin(request=request):
        raise console_forbidden_error(
            message="Local CLI chat is available only from the trusted local console."
        )


def is_runnable_file(path: Path) -> bool:
    """Check that a path resolves to a non-empty executable regular file.

    Args:
        path: Candidate executable path.
    Return:
        True when the resolved target file can be executed.
    """
    try:
        resolved = path.resolve(strict=True)
        result = (
            is_regular_non_symlink_file(path=resolved)
            and os.access(resolved, os.X_OK)
            and resolved.stat().st_size > 0
        )
    except OSError, RuntimeError:
        return False
    return result


def looks_like_native_or_script(path: Path) -> bool:
    """Check the file header without executing it.

    Args:
        path: Candidate executable path.
    Return:
        True for Mach-O/ELF binaries and shebang scripts.
    """
    try:
        with path.open("rb") as handle:
            header = handle.read(4)
    except OSError:
        return False
    result = header.startswith(b"#!") or header in _MACHO_ELF_MAGICS
    return result


def apply_cli_enabled_flags(
    *,
    snapshot: CliSettingsResponse,
    enabled_map: dict[str, bool],
) -> CliSettingsResponse:
    """Create a strict CliSettingsResponse merging persisted enabled flags onto every tool entry.

    Args:
        snapshot: Existing CLI detection snapshot from Runner.
        enabled_map: Persisted enabled flags keyed by CLI tool name.
    Return:
        Fresh strictly validated CliSettingsResponse with authoritative enabled flags.
    """
    updated_tools = [
        CliToolStatus(
            tool=item.tool,
            display_name=item.display_name,
            configured_path=item.configured_path,
            effective_path=item.effective_path,
            source=item.source,
            detected_candidates=list(item.detected_candidates),
            executable_valid=item.executable_valid,
            version=item.version,
            login_state=item.login_state,
            login_detail=item.login_detail,
            json_stream_mode=item.json_stream_mode,
            notes=list(item.notes),
            enabled=enabled_map.get(item.tool, True),
        )
        for item in snapshot.tools
    ]
    result = CliSettingsResponse(tools=updated_tools, detected_at_ms=snapshot.detected_at_ms)
    return result


def append_cli_sync_note(
    snapshot: CliSettingsResponse,
    *,
    sync_note: str,
) -> CliSettingsResponse:
    """Create a strict CliSettingsResponse appending a sync note to every tool entry.

    Args:
        snapshot: Existing CLI detection snapshot.
        sync_note: Upstream synchronization status note to append.
    Return:
        Fresh strictly validated CliSettingsResponse without using model_copy.
    """
    updated_tools = [
        CliToolStatus(
            tool=item.tool,
            display_name=item.display_name,
            configured_path=item.configured_path,
            effective_path=item.effective_path,
            source=item.source,
            detected_candidates=list(item.detected_candidates),
            executable_valid=item.executable_valid,
            version=item.version,
            login_state=item.login_state,
            login_detail=item.login_detail,
            json_stream_mode=item.json_stream_mode,
            notes=[*item.notes, sync_note],
            enabled=item.enabled,
        )
        for item in snapshot.tools
    ]
    result = CliSettingsResponse(tools=updated_tools, detected_at_ms=snapshot.detected_at_ms)
    return result


def explicit_orchestration_authorization(*, request: Request) -> str | None:
    """Extract an optional explicit Orchestration authorization header from a local Console request.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        Trimmed Authorization header string when present, else None.
    """
    orch_auth = request.headers.get("x-orchestration-authorization")
    bearer_auth = request.headers.get("authorization")
    raw = orch_auth if orch_auth is not None and orch_auth.strip() else bearer_auth
    cleaned = raw.strip() if raw is not None and raw.strip() else None
    return cleaned


__all__ = [
    "CLI_BINARY_NAMES",
    "CLI_DISPLAY_NAMES",
    "CLI_ENABLED_META_KEY_PREFIX",
    "CLI_JSON_MODES",
    "META_KEY_PREFIX",
    "append_cli_sync_note",
    "apply_cli_enabled_flags",
    "effective_forbidden_build_roots",
    "ensure_local_cli_chat_request",
    "explicit_orchestration_authorization",
    "is_direct_local_request",
    "is_in_process_test_peer",
    "is_loopback_peer_request",
    "is_runnable_file",
    "is_trusted_local_origin",
    "is_under_forbidden_build_root",
    "looks_like_native_or_script",
    "request_has_forwarded_headers",
]
