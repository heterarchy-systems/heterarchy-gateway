"""Workspace skills requested by scheduled chat must reach its actual Runner payload."""

from pathlib import Path

import httpx
import pytest
from fastapi import status

from app.console.application.console_chat_app import build_runner_turn_dispatch_context
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema


@pytest.mark.asyncio
async def test_workspace_skill_is_injected_into_runner_payload(tmp_path: Path) -> None:
    """A valid workspace-local skill must not silently disappear after schedule preflight."""
    skill_dir = tmp_path / ".agents" / "skills" / "scheduled-local-contract"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: scheduled-local-contract\ndescription: Local regression contract\n---\n"
        "Require evidence from the exact scheduled workspace.\n",
        encoding="utf-8",
    )
    async with IsolatedPostgresSchema() as pg_schema:
        database = ConsoleDatabase.from_settings(
            settings=(
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
        )
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                payload = (
                    await build_runner_turn_dispatch_context(
                        session=session,
                        request=ConsoleChatRequest(
                            thread_id="thread-local-skill",
                            workspace_path=str(tmp_path),
                            message="Inspect the current task",
                            attached_skills=("scheduled-local-contract",),
                            workspace_id=None,
                        ),
                        run_id="run-local-skill",
                        workspace_cwd=tmp_path,
                        runner_effect="high",
                    )
                ).run_payload
            assert "Require evidence from the exact scheduled workspace." in payload["prompt"]
        finally:
            await database.dispose()


def test_explicit_missing_workspace_never_falls_back_to_unbound_runner(tmp_path: Path) -> None:
    """A vanished scheduled project must not silently become an unscoped CLI task."""
    runner_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/runs":
            runner_calls.append(request.url.path)
        return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"error": "no provider"})

    builder = GatewayTestClientBuilder().with_handler(handler)
    with builder.build_client() as client:
        response = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "scheduled-removed-project",
                "message": "Inspect this project",
                "workspace_path": str(tmp_path / "removed-project"),
                "workspace_id": None,
            },
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, response.text
        assert runner_calls == []
