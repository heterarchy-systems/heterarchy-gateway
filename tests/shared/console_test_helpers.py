"""Shared Console HTTP, MCP, and session-tracking helpers for contract tests."""

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_db_engine import ConsoleDatabase


def call_mcp_tool(
    client: TestClient, name: str, arguments: dict[str, JsonValue]
) -> tuple[bool, str]:
    """Invoke POST /mcp tools/call and return (isError, text)."""
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": name,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert reply.status_code == status.HTTP_200_OK, reply.text
    body = reply.json()["result"]
    is_error, text = body["isError"], body["content"][0]["text"]
    assert isinstance(text, str) and isinstance(is_error, bool)
    return is_error, text


def forge_failure_reply(*, failure: tuple[int, str], request_id: str) -> httpx.Response:
    """Build the failure envelope Forge sends for one ``(HTTP status, code)`` pair."""
    status_code, code = failure
    return httpx.Response(
        status_code,
        json={
            "forge_api": 1,
            "request_id": request_id,
            "ok": False,
            "error": {
                "code": code,
                "message": f"{code} by Forge",
                "category": "workspace_state",
                "retryable": False,
                "recovery_action": "inspect_workspace",
                "recovery_hint": "",
                "readback": None,
            },
        },
    )


def register_console_project(
    *, client: TestClient, project_id: str, display_name: str, host_path: Path
) -> str:
    """Register one local Console project and return its canonical workspace UUID."""
    host_path.mkdir(parents=True, exist_ok=True)
    resp = client.post(
        "/diagnostics/console/projects",
        json={"project_id": project_id, "display_name": display_name, "host_path": str(host_path)},
    )
    assert resp.status_code == status.HTTP_200_OK, resp.text
    for item in resp.json()["projects"]:
        if item["project_id"] == project_id:
            return str(item["workspace_id"])
    raise AssertionError(f"project {project_id} missing from projects response")


def track_open_sessions(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    """Count Console database sessions that were created and not yet closed."""
    open_sessions: set[AsyncSession] = set()
    original_create_session = ConsoleDatabase.create_session

    def tracked_create_session(self: ConsoleDatabase) -> AsyncSession:
        session = original_create_session(self)
        open_sessions.add(session)
        original_close = session.close

        async def tracked_close() -> None:
            try:
                await original_close()
            finally:
                open_sessions.discard(session)

        monkeypatch.setattr(session, "close", tracked_close)
        return session

    monkeypatch.setattr(ConsoleDatabase, "create_session", tracked_create_session)
    return lambda: len(open_sessions)
