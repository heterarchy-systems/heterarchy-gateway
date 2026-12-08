"""Isolated fixtures for durable scheduled execution contracts."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.console.application.console_chat_app import persist_chat_result
from app.console.application.hub.console_scheduled_run_app import admit_due_schedule_occurrences
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduleORM
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.types.base_types import JsonValue
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
    RequestHandler,
)
from tests.shared.postgres_test_schema import build_test_database_url, ensure_test_schema


class ScheduledTestBuilder:
    """Build isolated HTTP and database fixtures without real providers or live state."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self.database_url, self.schema_name = build_test_database_url()

    def client(self) -> TestClient:
        return GatewayTestClientBuilder().with_database_url(value=self.database_url).build_client()

    def daemon_client(self, *, handler: RequestHandler) -> TestClient:
        return (
            GatewayTestClientBuilder()
            .with_database_url(value=self.database_url)
            .with_schedule_daemon_execution(enabled=True)
            .with_handler(handler=handler)
            .build_client()
        )

    def database(self) -> ConsoleDatabase:
        settings = (
            GatewaySettingsBuilder().with_database_url(value=self.database_url).build_database()
        )
        return ConsoleDatabase.from_settings(settings=settings)

    def request(self, *, due_ms: int, thread_id: str = "scheduled-thread") -> dict[str, JsonValue]:
        return {
            "title": "Independent scheduled task",
            "workspace_id": None,
            "workspace_name": "General",
            "skill_package_id": None,
            "trigger": {"kind": "once", "run_at_ms": due_ms, "timezone": "Asia/Seoul"},
            "action": {
                "kind": "chat",
                "request": {
                    "thread_id": thread_id,
                    "workspace_id": None,
                    "workspace_name": "General",
                    "message": "Inspect the scheduled task",
                    "attached_skills": [],
                },
            },
        }

    async def admit(self, *, now_ms: int) -> int:
        await ensure_test_schema(database_url=self.database_url)
        database = self.database()
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                return await admit_due_schedule_occurrences(
                    session=session, now_ms=now_ms, limit=16
                )
        finally:
            await database.dispose()

    async def persist_receipt(
        self,
        *,
        thread_id: str = "scheduled-thread",
        execution_status: ConsoleChatExecutionStatusEnum = ConsoleChatExecutionStatusEnum.COMPLETED,
        error_code: ConsoleChatErrorCodeEnum | None = None,
    ) -> str:
        await ensure_test_schema(database_url=self.database_url)
        database = self.database()
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                response = await persist_chat_result(
                    session=session,
                    request=ConsoleChatRequest(
                        thread_id=thread_id,
                        workspace_id=None,
                        workspace_name="General",
                        message="Inspect the scheduled task",
                    ),
                    reply="Source-owned test response",
                    execution_status=execution_status,
                    latency_ms=1,
                    error_code=error_code,
                )
                return response.turn_id
        finally:
            await database.dispose()

    async def insert_legacy(self) -> None:
        await ensure_test_schema(database_url=self.database_url)
        database = self.database()
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                session.add(
                    ScheduleORM(
                        schedule_id="legacy-schedule",
                        title="Historical display-only schedule",
                        workspace_id=None,
                        workspace_name="General",
                        prompt_text="Do not dispatch this legacy record",
                        cron_expression="* * * * *",
                        frequency_label="Every minute",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=1,
                        last_run_status="TRIGGERED · Dispatched to General",
                        created_at_ms=1,
                        updated_at_ms=1,
                        team_id=None,
                        team_name=None,
                        organization_id=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state="approved",
                        escalation_reason=None,
                        inject_prior_summary=True,
                        trigger_json=None,
                        action_json=None,
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=None,
                        admission_revision=0,
                    )
                )
                await session.commit()
        finally:
            await database.dispose()
