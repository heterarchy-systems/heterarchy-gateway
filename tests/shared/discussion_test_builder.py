"""Shared Discussion, OAuth PKCE, project registration, SSE, and skill helpers for tests."""

import base64
import hashlib
import secrets
from pathlib import Path

import httpx
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

type CapturedUpstreamRequests = list[tuple[str, str, JsonValue | None, str | None]]


def write_skill_md(
    *,
    skill_dir: Path,
    name: str,
    description: str = "Test skill description",
    body: str = "Test skill body.\n",
) -> Path:
    """Create a valid ``SKILL.md`` under ``skill_dir`` and return its file path."""
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}",
        encoding="utf-8",
    )
    return skill_file


def write_executable(*, directory: Path, name: str) -> Path:
    """Create a runnable shell stub executable inside ``directory``."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o755)
    return target


def pkce_pair(*, verifier: str | None = None) -> tuple[str, str]:
    """Generate an RFC 7636 S256 ``(code_verifier, code_challenge)`` pair."""
    chosen = verifier if verifier is not None else secrets.token_urlsafe(48)
    digest = hashlib.sha256(chosen.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return chosen, challenge


def parse_sse_events(*, raw_text: str) -> list[tuple[str, JsonValue]]:
    """Parse UTF-8 SSE frames into ``(event_name, decoded_json_payload)`` pairs."""
    events: list[tuple[str, JsonValue]] = []
    for block in (item for item in raw_text.split("\n\n") if item.strip()):
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :].strip()
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        if not event_name or not data_lines:
            raise AssertionError(f"Malformed SSE frame: {block!r}")
        events.append((event_name, decode_json("\n".join(data_lines).encode("utf-8"))))
    return events


def register_console_project(
    *,
    client: TestClient,
    project_id: str,
    host_path: Path,
    display_name: str = "Test Project",
) -> None:
    """Register one Console Hub project via the public PUT endpoint."""
    response = client.put(
        f"/diagnostics/console/projects/{project_id}",
        json={
            "project_id": project_id,
            "display_name": display_name,
            "host_path": str(host_path),
        },
    )
    assert response.status_code == status.HTTP_200_OK, response.text


def build_capturing_route_client(
    *,
    routes: RouteResponseTable,
    captured: CapturedUpstreamRequests,
    bearer_token: str,
) -> TestClient:
    """Build a Gateway TestClient capturing method, path, JSON body, and auth header."""

    def on_match(request: httpx.Request) -> None:
        body = decode_json(request.content) if request.content else None
        captured.append(
            (request.method, request.url.path, body, request.headers.get("authorization"))
        )

    return (
        GatewayTestClientBuilder()
        .with_route_table(routes, on_match=on_match)
        .with_bearer_auth(bearer_token)
        .build_client()
    )
