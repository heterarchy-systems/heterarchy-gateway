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
_MACHO_ELF_MAGICS: Final[tuple[bytes, ...]] = (
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\x7fELF",
)

CLI_BINARY_NAMES: Final[dict[str, tuple[str, ...]]] = {
    ConsoleCliProviderEnum.CODEX.value: ("codex",),
    ConsoleCliProviderEnum.AGY.value: ("agy", "antigravity"),
}
CLI_DISPLAY_NAMES: Final[dict[str, str]] = {
    ConsoleCliProviderEnum.CODEX.value: "Codex CLI",
    ConsoleCliProviderEnum.AGY.value: "Antigravity CLI (agy)",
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
}


def ensure_local_cli_chat_request(request: Request) -> None:
    """Allow CLI execution only through the local console origin and direct loopback peer.

    Args:
        request: Incoming console chat or CLI request.
    Return:
        None when the direct local request is trusted.
    Raises:
        HTTPException: Request is remote, forwarded, or targets a non-local origin.
    """
    peer_host = request.client.host if request.client is not None else ""
    is_test_client = peer_host == "testclient"
    try:
        is_loopback_peer = ipaddress.ip_address(peer_host).is_loopback
    except ValueError:
        is_loopback_peer = False

    forwarded_headers = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")
    has_forwarded_peer = any(request.headers.get(header) for header in forwarded_headers)
    host = urlsplit(f"//{request.headers.get('host', '')}").hostname
    is_local_host = host in {"localhost", "127.0.0.1", "::1", "testserver"}

    origin = request.headers.get("origin")
    if origin is None:
        is_local_origin = True
    elif origin == "null":
        is_local_origin = False
    else:
        origin_parts = urlsplit(origin)
        is_local_origin = origin_parts.scheme in {"http", "https"} and origin_parts.hostname in {
            "localhost",
            "127.0.0.1",
            "::1",
        }

    if not (is_loopback_peer or is_test_client) or not is_local_host or not is_local_origin:
        raise console_forbidden_error(
            message="Local CLI chat is available only from the trusted local console."
        )
    if has_forwarded_peer:
        raise console_forbidden_error(
            message="Forwarded requests cannot invoke a locally authenticated CLI."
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
        )
        for item in snapshot.tools
    ]
    result = CliSettingsResponse(tools=updated_tools, detected_at_ms=snapshot.detected_at_ms)
    return result


__all__ = [
    "CLI_BINARY_NAMES",
    "CLI_DISPLAY_NAMES",
    "CLI_JSON_MODES",
    "META_KEY_PREFIX",
    "append_cli_sync_note",
    "effective_forbidden_build_roots",
    "ensure_local_cli_chat_request",
    "is_runnable_file",
    "is_under_forbidden_build_root",
    "looks_like_native_or_script",
]
