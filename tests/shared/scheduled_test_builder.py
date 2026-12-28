"""Isolated fixtures for durable scheduled execution contracts."""

import json
from pathlib import Path

import httpx
from fastapi import status
from fastapi.testclient import TestClient

from app.console.application.console_chat_app import persist_chat_result
from app.console.application.hub.console_scheduled_run_app import admit_due_schedule_occurrences
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduleORM
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.hub.console_schedule_schema import SchedulesResponse
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleOnParkedPolicyEnum
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
    RequestHandler,
)
from tests.shared.postgres_test_schema import (
    allocate_test_database_url,
    ensure_test_schema,
)

CALL_BUDGET_PATH = "/internal/v1/schedule-call-budget"


def call_budget_reply(*, used: int, limit: int) -> httpx.Response:
    """Build Orchestration's answer to a schedule call-budget question."""
    return httpx.Response(
        status.HTTP_200_OK,
        json={"callsUsed": used, "callLimit": limit, "allowed": used < limit},
    )


class ScheduledTestBuilder:
    """Build isolated HTTP and database fixtures without real providers or live state."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self.database_url, self.schema_name = allocate_test_database_url()

    def client(self) -> TestClient:
        return GatewayTestClientBuilder().with_database_url(value=self.database_url).build_client()

    def daemon_client(
        self,
        *,
        handler: RequestHandler,
        runner_config_handler: RequestHandler | None,
    ) -> TestClient:
        """Build a daemon client whose Orchestration always leaves call budget."""

        def with_call_budget(request: httpx.Request) -> httpx.Response:
            if request.url.path == CALL_BUDGET_PATH:
                return call_budget_reply(used=0, limit=1)
            return handler(request)

        return self.daemon_client_without_call_budget(
            handler=with_call_budget, runner_config_handler=runner_config_handler
        )

    def daemon_client_without_call_budget(
        self,
        *,
        handler: RequestHandler,
        runner_config_handler: RequestHandler | None,
    ) -> TestClient:
        """Build a daemon client whose handler answers the call-budget route itself."""
        auth_dir = self._root / "gateway-auth"
        auth_dir.mkdir(parents=True, exist_ok=True)
        (auth_dir / "operator.token").write_text("test-operator-token\n", encoding="utf-8")
        (auth_dir / "forge-api.token").write_text("test-forge-token\n", encoding="utf-8")
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(value=self.database_url)
            .with_schedule_daemon_execution(enabled=True)
            .with_local_auth_fallback_dir(path=auth_dir)
            .with_handler(handler=handler)
        )
        if runner_config_handler is not None:
            builder.with_runner_config_handler(runner_config_handler)
        return builder.build_client()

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
            "frequency_label": None,
            "team_id": None,
            "team_name": None,
            "organization_id": None,
            "organizer_profile_id": None,
            "organizer_name": None,
            "organizer_role": None,
            "source_session_id": None,
            "escalation_reason": None,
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
        error_code: ConsoleChatErrorCodeEnum | None,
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
                    events=(),
                    reasoning_summary=None,
                    mcp_receipt=None,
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


def create_cron_chat_schedule(
    *,
    client: TestClient,
    builder: ScheduledTestBuilder,
    on_parked: ScheduleOnParkedPolicyEnum,
    base_now_ms: int,
    schedules_path: str = "/diagnostics/console/schedules",
    cron_expression: str = "*/5 * * * *",
    max_consecutive_failures: int = 3,
) -> str:
    """Create one cron chat schedule through the HTTP API and return its schedule_id."""
    payload = builder.request(due_ms=base_now_ms)
    payload["trigger"] = {
        "kind": "cron",
        "cron_expression": cron_expression,
        "timezone": "UTC",
    }
    payload["on_parked"] = on_parked.value
    payload["max_consecutive_failures"] = max_consecutive_failures
    created = client.post(schedules_path, json=payload)
    assert created.status_code == status.HTTP_200_OK, created.text
    parsed = SchedulesResponse.model_validate_json(created.content)
    return parsed.schedules[0].schedule_id


def build_dag_action_json(
    *,
    workspace_id: str,
    schedule_prompt: str = "Review quant portfolio",
    workspace_host_path: str = "/workspace/herterarchy-test-workspace",
) -> str:
    """Serialize one minimal valid ScheduledDagAction JSON string for direct ORM setup."""
    location_id = "00000000-0000-0000-0000-000000000003"
    action: JsonObject = {
        "kind": "dag",
        "request": {
            "scope": {
                "workspace_id": workspace_id,
                "workspace_revision": 1,
                "locator": {
                    "location_id": location_id,
                    "expected_revision": 1,
                    "relative_root": "repo",
                },
            },
            "authority": None,
            "count": 3,
            "provider": "claude",
            "model_id": "claude-sonnet-5-5",
            "effect": "high",
            "prompt": schedule_prompt,
            "approval_mode": "ask_for_approval",
            "agent_slots": [
                {
                    "slotIndex": 0,
                    "rosterName": "coordinator",
                    "role": "COORDINATOR",
                    "provider": "claude",
                    "modelId": "claude-sonnet-5-5",
                    "effect": "high",
                    "selectionMode": "manual",
                    "selectionReason": None,
                    "writeFiles": None,
                    "objective": "Lead check",
                    "allowSubagents": False,
                },
            ],
            "excluded_model_ids": [],
            "workspace_host_path": workspace_host_path,
            "staged_dag_waves": False,
            "autonomous_coordinator": True,
        },
    }
    return json.dumps(action)
