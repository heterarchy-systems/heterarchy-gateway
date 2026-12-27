"""Contract tests for autonomous Organization Team scheduling, approval gates, continuity, and MCP."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.console.application.dag_run.console_dag_run_context_app import expected_forge_locator
from app.console.application.hub.schedule.console_schedule_team_app import (
    configured_discussion_seats,
    discussion_request_with_seats,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import HubMetaORM, ScheduledOccurrenceORM
from app.console.schema.discussion.console_discussion_handoff_schema import (
    DiscussionScheduleHandoffResponse,
)
from app.console.schema.discussion.console_discussion_request_schema import (
    CreateDiscussionRequest,
    DiscussionSeatSpecInputSchema,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledJobItem,
    ScheduledOccurrenceItem,
    SchedulesResponse,
)
from app.console.utils import cli_utils
from app.console.utils.discussion_request_validation_utils import (
    validate_and_serialize_discussion_participants,
)
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.types.base_types import JsonObject, JsonValue
from tests.console.discussion_wire_builder import session_wire
from tests.console.schedule_receipt_driver import ClaimedOccurrence, no_upstream
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.console_test_helpers import forge_failure_reply
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.scheduled_test_builder import ScheduledTestBuilder

_SCHEDULES = "/diagnostics/console/schedules"
_RUNS = "/diagnostics/console/schedule-runs"


def _find_schedule(*, client: TestClient, schedule_id: str) -> ScheduledJobItem:
    """Read schedules list and return the exact ScheduledJobItem matching schedule_id."""
    parsed = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content)
    return next(item for item in parsed.schedules if item.schedule_id == schedule_id)


async def _set_cli_tool_enabled(*, database_url: str, tool: str, enabled: bool) -> None:
    """Upsert a CLI enabled flag in hub_meta for schedule preflight tests."""
    db = ConsoleDatabase.from_settings(
        settings=DatabaseSettings(
            _env_file=None,
            database_url=database_url,
            database_pool_size=2,
            database_max_overflow=2,
            database_pool_timeout_seconds=5.0,
            database_echo=False,
        )
    )
    await db.ensure_schema()
    try:
        key = f"{cli_utils.CLI_ENABLED_META_KEY_PREFIX}{tool}"
        async with db.create_session() as session:
            existing = await session.get(HubMetaORM, key)
            val = "true" if enabled else "false"
            if existing is None:
                session.add(HubMetaORM(key=key, value=val))
            else:
                existing.value = val
            await session.commit()
    finally:
        await db.dispose()


def _wait_for_schedule_occurrence(
    *,
    client: TestClient,
    schedule_id: str,
    expected_occurrence_id: str | None,
    timeout_seconds: float = 5.0,
) -> ScheduledOccurrenceItem:
    """Poll GET /diagnostics/console/schedules until target schedule occurrence is terminal."""
    deadline = time.monotonic() + timeout_seconds
    terminal = {"completed", "failed", "blocked", "dispatch_unknown", "skipped"}
    while time.monotonic() < deadline:
        item = _find_schedule(client=client, schedule_id=schedule_id)
        occ = item.last_occurrence
        if (
            occ is not None
            and (expected_occurrence_id is None or occ.occurrence_id == expected_occurrence_id)
            and str(occ.status) in terminal
        ):
            return occ
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for schedule {schedule_id} occurrence to settle")


def _issue_mcp_bearer_headers(*, client: TestClient) -> dict[str, str]:
    """Issue a local client_credentials OAuth bearer token for POST /mcp tests."""
    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "org-scheduler-agent",
            "grant_types": ["client_credentials"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    ).json()
    tok = client.post(
        "/oauth/token",
        json={
            "grant_type": "client_credentials",
            "client_id": reg["client_id"],
            "client_secret": reg["client_secret"],
            "scope": "mcp:tools mcp:read mcp:write",
        },
    ).json()
    init = client.post(
        "/mcp",
        headers={"authorization": f"Bearer {tok['access_token']}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        },
    )
    assert init.status_code == status.HTTP_200_OK, init.text
    return {"authorization": f"Bearer {tok['access_token']}"}


def _call_mcp_tool(
    *,
    client: TestClient,
    headers: dict[str, str],
    name: str,
    arguments: JsonObject,
) -> tuple[bool, str]:
    """Execute one tools/call JSON-RPC request against POST /mcp and return (is_error, text)."""
    resp = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert resp.status_code == status.HTTP_200_OK, resp.text
    result = resp.json()["result"]
    return (bool(result["isError"]), str(result["content"][0]["text"]))


def _profile_payload(
    *,
    profile_id: str,
    display_name: str,
    cli_engine: str,
    preferred_model: str | None,
    preferred_reasoning: str = "high",
    persona_skill_id: str | None = None,
    now_ms: int,
) -> JsonObject:
    """Build a valid Orchestration ProfileResponse wire payload."""
    exec_pref: JsonValue = (
        {
            "cliEngine": cli_engine,
            "preferredModel": preferred_model,
            "preferredReasoning": preferred_reasoning,
            "capabilities": [],
            "rolePromptDigestHex": None,
        }
        if preferred_model is not None
        else None
    )
    return {
        "profileId": profile_id,
        "requestId": str(uuid4()),
        "stableName": display_name.lower().replace(" ", "-"),
        "displayName": display_name,
        "providerFamily": "chatgpt",
        "preferredModel": preferred_model,
        "preferredReasoning": preferred_reasoning,
        "personaSkillId": persona_skill_id,
        "baseCapabilities": [],
        "lifecycleState": "active",
        "creationOrigin": "user_manual",
        "createdAtMs": now_ms - 10_000,
        "updatedAtMs": now_ms,
        "lastUsedAtMs": None,
        "revision": 1,
        "executionPreference": exec_pref,
    }


def _discussion_turn_payload(
    *,
    turn_seq: int,
    role: str,
    model: str,
    text: str,
    now_ms: int,
) -> JsonObject:
    """Build a valid DiscussionTurnSchema JSON payload."""
    return {
        "turnSeq": turn_seq,
        "role": role,
        "model": model,
        "text": text,
        "reasoningSummary": None,
        "jobId": f"job-{turn_seq}",
        "roundIndex": 1,
        "stepLabel": None,
        "isSteering": False,
        "events": [],
        "latencyMs": 10,
        "createdAtMs": now_ms,
    }


def _discussion_action_payload(*, workspace_id: str | None, goal: str) -> JsonObject:
    """Build a valid ScheduledDiscussionAction JSON payload."""
    return {
        "kind": "discussion",
        "request": {
            "requestId": str(uuid4()),
            "goal": goal,
            "workspaceId": workspace_id,
            "workspaceName": "Core Workspace",
            "models": {
                "a": {
                    "id": "gpt-6.2-sol",
                    "provider": "codex",
                    "modelId": "gpt-6.2-sol",
                    "effect": "high",
                    "label": None,
                    "assistant": None,
                },
                "moderator": {
                    "id": "gpt-6.2-astra",
                    "provider": "codex",
                    "modelId": "gpt-6.2-astra",
                    "effect": "high",
                    "label": None,
                    "assistant": None,
                },
                "b": {
                    "id": "gpt-6.1-terra",
                    "provider": "codex",
                    "modelId": "gpt-6.1-terra",
                    "effect": "high",
                    "label": None,
                    "assistant": None,
                },
            },
            "presetId": None,
            "maxRounds": None,
            "workspacePath": None,
        },
    }


def _dag_action_payload(
    *,
    workspace_id: str,
    location_id: str,
    host_path: str,
    approval_mode: str,
    prompt: str = "Audit repository invariants",
) -> JsonObject:
    """Build a valid ScheduledDagAction JSON payload."""
    return {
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
            "count": 2,
            "provider": "codex",
            "model_id": "gpt-6.2-astra",
            "effect": "high",
            "prompt": prompt,
            "approval_mode": approval_mode,
            "agent_slots": [],
            "excluded_model_ids": [],
            "workspace_host_path": host_path,
            "staged_dag_waves": False,
            "autonomous_coordinator": True,
        },
    }


def test_differential_autonomy_gate_approval_toggle_and_update_lifecycle(tmp_path: Path) -> None:
    """Verify immediate autonomous activation vs CEO approval gate, 409 toggle block, and PUT update."""
    builder = ScheduledTestBuilder(root=tmp_path)
    ws_id, loc_id = str(uuid4()), str(uuid4())
    team_id, native_org_id = str(uuid4()), str(uuid4())
    now_ms = now_epoch_ms()
    future_ms = now_ms + 3_600_000

    cases: dict[str, tuple[dict[str, JsonValue], str, bool]] = {
        "user_default_approved": (
            {
                **builder.request(due_ms=future_ms, thread_id="u-1"),
                "created_by_kind": "user",
            },
            "approved",
            True,
        ),
        "user_explicit_ceo_gate": (
            {
                **builder.request(due_ms=future_ms, thread_id="u-2"),
                "created_by_kind": "user",
                "requires_ceo_approval": True,
            },
            "pending_ceo_approval",
            False,
        ),
        "agent_discussion_immediate": (
            {
                "title": "Weekly Architecture Council",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "team_name": "Architecture Team",
                "created_by_kind": "discussion_handoff",
                "source_session_id": "disc-origin-1",
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "*/15 * * * *",
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "escalation_reason": None,
                "action": _discussion_action_payload(
                    workspace_id=ws_id,
                    goal="Review weekly subsystem drift",
                ),
            },
            "approved",
            True,
        ),
        "agent_write_dag_hourly_immediate": (
            {
                "title": "Hourly Hygiene Sweep",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "0 * * * *",
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_id": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="approve_for_me",
                ),
            },
            "approved",
            True,
        ),
        "agent_write_dag_subhourly_escalates": (
            {
                "title": "Rapid 30m Write DAG",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "*/30 * * * *",
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_id": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="approve_for_me",
                ),
            },
            "pending_ceo_approval",
            False,
        ),
        "agent_full_access_chat_escalates": (
            {
                "title": "Full Host Audit",
                "workspace_id": None,
                "workspace_name": "General",
                "skill_package_id": None,
                "created_by_kind": "agent_mcp",
                # "trigger" is stamped right before this case's POST in the loop below.
                "frequency_label": None,
                "team_id": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": {
                    "kind": "chat",
                    "request": {
                        "thread_id": "full-access-thread",
                        "workspace_id": None,
                        "workspace_name": "General",
                        "message": "Run full host inspection",
                        "approval_mode": "full-access",
                    },
                },
            },
            "pending_ceo_approval",
            False,
        ),
        "agent_native_team_write_dag_subhourly_escalates": (
            {
                "title": "Rapid Native Team Write DAG",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "organization_id": native_org_id,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "*/20 * * * *",
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_name": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="approve_for_me",
                ),
            },
            "pending_ceo_approval",
            False,
        ),
    }

    created_by_case: dict[str, ScheduledJobItem] = {}
    organization_route = ("GET", f"/internal/v1/workspaces/{ws_id}/organizations")
    organization_reply = _workspace_organization_reply(
        workspace_id=ws_id, organization_id=native_org_id
    )
    with (
        GatewayTestClientBuilder()
        .with_database_url(value=builder.database_url)
        .with_route_table({organization_route: organization_reply}, on_match=None)
        .build_client() as client
    ):
        known: set[str] = set()
        for case_id, (payload, expected_state, expected_enabled) in cases.items():
            # The app rejects run_at_ms <= now, so the one-shot time must be taken at send time;
            # it still elapses before the approval below (time.sleep(1.6)).
            body = (
                {
                    **payload,
                    "trigger": {
                        "kind": "once",
                        "run_at_ms": now_epoch_ms() + 1_500,
                        "timezone": "Asia/Seoul",
                    },
                }
                if case_id == "agent_full_access_chat_escalates"
                else payload
            )
            resp = client.post(_SCHEDULES, json=body)
            assert resp.status_code == status.HTTP_200_OK, (case_id, resp.text)
            parsed = SchedulesResponse.model_validate_json(resp.content)
            created = next(item for item in parsed.schedules if item.schedule_id not in known)
            known.add(created.schedule_id)
            created_by_case[case_id] = created
            assert str(created.approval_state) == expected_state, case_id
            assert created.enabled is expected_enabled, case_id
            if expected_enabled:
                assert created.next_run_at_ms is not None, case_id
            else:
                assert created.next_run_at_ms is None, case_id
                assert created.escalation_reason is not None and created.escalation_reason.strip()

        pending_once = created_by_case["agent_full_access_chat_escalates"]
        blocked_toggle = client.patch(
            f"{_SCHEDULES}/{pending_once.schedule_id}",
            json={"enabled": True},
        )
        assert blocked_toggle.status_code == status.HTTP_409_CONFLICT

        time.sleep(1.6)
        approve_at_ms = now_epoch_ms()
        approved_resp = client.post(
            f"{_SCHEDULES}/{pending_once.schedule_id}/approval",
            json={"decision": "approve"},
        )
        assert approved_resp.status_code == status.HTTP_200_OK, approved_resp.text
        approved_item = _find_schedule(client=client, schedule_id=pending_once.schedule_id)
        assert str(approved_item.approval_state) == "approved"
        assert approved_item.enabled is True
        assert (
            approved_item.next_run_at_ms is not None
            and approved_item.next_run_at_ms >= approve_at_ms + 4_000
        )

        pending_dag = created_by_case["agent_write_dag_subhourly_escalates"]
        rejected_resp = client.post(
            f"{_SCHEDULES}/{pending_dag.schedule_id}/approval",
            json={"decision": "reject"},
        )
        assert rejected_resp.status_code == status.HTTP_200_OK, rejected_resp.text
        rejected_item = _find_schedule(client=client, schedule_id=pending_dag.schedule_id)
        assert str(rejected_item.approval_state) == "rejected"
        assert rejected_item.enabled is False
        assert rejected_item.next_run_at_ms is None
        assert (
            client.patch(
                f"{_SCHEDULES}/{rejected_item.schedule_id}",
                json={"enabled": True},
            ).status_code
            == status.HTTP_409_CONFLICT
        )

        editable = created_by_case["agent_discussion_immediate"]
        put_resp = client.put(
            f"{_SCHEDULES}/{editable.schedule_id}",
            json={
                "title": "Updated Biweekly Architecture Council",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "team_id": team_id,
                "team_name": "Core Architecture Team",
                "inject_prior_summary": False,
                "enabled": True,
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "0 10 * * 1",
                    "timezone": "Asia/Seoul",
                },
                "action": _discussion_action_payload(
                    workspace_id=ws_id,
                    goal="Updated agenda for architecture review",
                ),
                "frequency_label": None,
                "organization_id": None,
                "organizer_name": None,
                "organizer_profile_id": None,
                "organizer_role": None,
                "skill_package_id": None,
            },
        )
        assert put_resp.status_code == status.HTTP_200_OK, put_resp.text
        updated_item = _find_schedule(client=client, schedule_id=editable.schedule_id)
        assert updated_item.title == "Updated Biweekly Architecture Council"
        assert updated_item.team_name == "Core Architecture Team"
        assert updated_item.inject_prior_summary is False
        assert updated_item.cron_expression == "0 10 * * 1"


def test_team_roster_resolution_prior_summary_continuity_and_fail_closed_blocking(
    tmp_path: Path,
) -> None:
    """Verify dynamic Team staffing, Moderator/Chat/DAG result_summary continuity, and retired blocking."""
    builder = ScheduledTestBuilder(root=tmp_path)
    ws_id, loc_id, team_id = str(uuid4()), str(uuid4()), str(uuid4())
    leader_prof_id = str(uuid4())
    member_a_prof_id = str(uuid4())
    member_b_prof_id = str(uuid4())
    member_c_prof_id = str(uuid4())
    leader_part_id = str(uuid4())
    dag_run_id = str(uuid4())

    scope_dict = {
        "workspace_id": ws_id,
        "workspace_revision": 1,
        "locator": {
            "location_id": loc_id,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    locator = expected_forge_locator(scope=ForgeWorkspaceScope.model_validate(scope_dict))

    team_state = ["active"]
    member_state = ["joined"]
    truncated = [False]
    listed_team_id = [team_id]
    disc_creates: list[JsonObject] = []
    disc_created_ms: dict[str, int] = {}
    dag_created_ms = [0]
    chat_runs: list[JsonObject] = []
    # Longer than the list preview, so that a cut hand-over to the next run would be noticed.
    chat_reply_tail = ": green across all nodes." + " node ok." * 400
    dag_launches: list[JsonObject] = []
    runner_config_fail = [False]

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "PUT" and path == "/v1/cli/config" and runner_config_fail[0]:
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={"code": "SYNTHETIC_RUNNER_CONFIG_UNAVAILABLE"},
            )
        if request.method == "PUT" and path == "/v1/cli/config":
            runner_config: JsonObject = json.loads(request.content.decode("utf-8"))
            return httpx.Response(status.HTTP_200_OK, json=runner_config)
        if request.method == "GET" and path == f"/internal/v1/workspaces/{ws_id}/teams":
            assert request.url.params["limit"] == "256"
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "items": [
                        {
                            "teamId": listed_team_id[0],
                            "workspaceId": ws_id,
                            "name": "Platform Reliability Team",
                            "purpose": "Weekly reliability & incident review",
                            "state": team_state[0],
                            "revision": 1,
                            "createdAtMs": now_ms - 50_000,
                            "updatedAtMs": now_ms,
                            "formedAtMs": now_ms - 40_000,
                        }
                    ],
                    "truncated": truncated[0],
                },
            )
        if (
            request.method == "GET"
            and path == f"/internal/v1/workspaces/{ws_id}/teams/{team_id}/members"
        ):
            assert request.url.params["limit"] == "256"
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "items": [
                        {
                            "participationId": leader_part_id,
                            "profileId": leader_prof_id,
                            "role": "leader",
                            "state": member_state[0],
                            "revision": 1,
                            "joinedAtMs": now_ms - 40_000,
                            "leftAtMs": None if member_state[0] == "joined" else now_ms,
                        },
                        {
                            "participationId": str(uuid4()),
                            "profileId": member_a_prof_id,
                            "role": "verifier",
                            "state": member_state[0],
                            "revision": 1,
                            "joinedAtMs": now_ms - 35_000,
                            "leftAtMs": None if member_state[0] == "joined" else now_ms,
                        },
                        {
                            "participationId": str(uuid4()),
                            "profileId": member_b_prof_id,
                            "role": "worker",
                            "state": member_state[0],
                            "revision": 1,
                            "joinedAtMs": now_ms - 30_000,
                            "leftAtMs": None if member_state[0] == "joined" else now_ms,
                        },
                        {
                            "participationId": str(uuid4()),
                            "profileId": member_c_prof_id,
                            "role": "worker",
                            "state": member_state[0],
                            "revision": 1,
                            "joinedAtMs": now_ms - 25_000,
                            "leftAtMs": None if member_state[0] == "joined" else now_ms,
                        },
                    ],
                    "truncated": truncated[0],
                },
            )
        if request.method == "GET" and path.startswith("/internal/v1/agent-profiles/"):
            prof_id = path.rsplit("/", 1)[-1]
            if prof_id == leader_prof_id:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json=_profile_payload(
                        profile_id=prof_id,
                        display_name="Chief Architect",
                        cli_engine="claude",
                        preferred_model="claude-opus-4-7",
                        preferred_reasoning="high",
                        now_ms=now_ms,
                    ),
                )
            if prof_id == member_a_prof_id:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json=_profile_payload(
                        profile_id=prof_id,
                        display_name="Security Auditor",
                        cli_engine="codex",
                        preferred_model="gpt-6.2-sol",
                        preferred_reasoning="xhigh",
                        persona_skill_id="persona-auditor",
                        now_ms=now_ms,
                    ),
                )
            if prof_id == member_b_prof_id:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json=_profile_payload(
                        profile_id=prof_id,
                        display_name="Systems Builder",
                        cli_engine="agy",
                        preferred_model="gemini-3.1-pro",
                        preferred_reasoning="high",
                        now_ms=now_ms,
                    ),
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json=_profile_payload(
                    profile_id=prof_id,
                    display_name="Unconfigured Specialist",
                    cli_engine="codex",
                    preferred_model=None,
                    now_ms=now_ms,
                ),
            )
        if request.method == "POST" and path == "/v1/discussions":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            disc_creates.append(body)
            sess_id = f"disc-team-run-{len(disc_creates)}"
            disc_created_ms[sess_id] = now_ms
            doc = session_wire(session_id=sess_id)
            doc["workspaceId"] = ws_id
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "completed"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            doc["turns"] = [
                _discussion_turn_payload(
                    turn_seq=1,
                    role="a",
                    model="gpt-6.2-sol",
                    text="Debater A evidence",
                    now_ms=now_ms,
                ),
                _discussion_turn_payload(
                    turn_seq=2,
                    role="moderator",
                    model="claude-opus-4-7",
                    text=f"Moderator conclusion #{len(disc_creates)}: ship circuit breaker.",
                    now_ms=now_ms,
                ),
            ]
            return httpx.Response(status.HTTP_201_CREATED, json=doc)
        if request.method == "GET" and path.startswith("/v1/discussions/disc-team-run-"):
            sess_id = path.rsplit("/", 1)[-1]
            doc = session_wire(session_id=sess_id)
            doc["workspaceId"] = ws_id
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "completed"
            doc["createdAtMs"] = disc_created_ms.get(sess_id, now_ms)
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_200_OK, json=doc)
        if request.method == "POST" and path == "/v1/runs":
            body = json.loads(request.content.decode("utf-8"))
            chat_runs.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": body["run_id"],
                    "execution_status": "completed",
                    "reply": f"Leader chat summary #{len(chat_runs)}{chat_reply_tail}",
                    "latency_ms": 5,
                },
            )
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            req_id = cmd["request_id"]
            if cmd["op"] == "location.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "location_id": loc_id,
                                    "display_name": "local",
                                    "state": "enabled",
                                    "revision": 1,
                                }
                            ]
                        },
                    },
                )
            if cmd["op"] == "workspace.inventory":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "location_id": loc_id,
                            "location_revision": 1,
                            "entries": [
                                {
                                    "status": "registered",
                                    "locator": locator,
                                    "display_name": "repo",
                                    "workspace": {
                                        "workspace_id": ws_id,
                                        "workspace_revision": 1,
                                        "location_id": loc_id,
                                        "root_path_base64": "L3RtcC9yZXBv",
                                        "root_fingerprint": "a" * 32,
                                        "created_at_ms": now_ms - 10_000,
                                        "updated_at_ms": now_ms,
                                    },
                                }
                            ],
                        },
                    },
                )
        if request.method == "POST" and path == f"/v1/workspaces/{ws_id}/dag-runs/launch":
            body = json.loads(request.content.decode("utf-8"))
            dag_launches.append(body)
            dag_created_ms[0] = now_ms
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=ws_id,
                        dag_run_id=dag_run_id,
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "members": [],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{ws_id}/dag-runs/{dag_run_id}":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=ws_id,
                        dag_run_id=dag_run_id,
                        state="SETTLED",
                        created_at_ms=dag_created_ms[0] or now_ms,
                    ),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE",
                    "terminalDisposition": "DELIVERED",
                    "terminalSummary": "Settled 3 verification nodes cleanly.",
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    with builder.daemon_client(handler=handler, runner_config_handler=handler) as client:
        disc_resp = client.post(
            _SCHEDULES,
            json={
                "title": "Team Discussion Cadence",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "team_name": "Platform Reliability Team",
                "created_by_kind": "agent_mcp",
                "inject_prior_summary": True,
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "0 9 * * 1",
                    "timezone": "Asia/Seoul",
                },
                "action": _discussion_action_payload(
                    workspace_id=ws_id,
                    goal="Assess error budget burn rate",
                ),
                "escalation_reason": None,
                "frequency_label": None,
                "organization_id": None,
                "organizer_name": None,
                "organizer_profile_id": None,
                "organizer_role": None,
                "source_session_id": None,
            },
        )
        assert disc_resp.status_code == status.HTTP_200_OK, disc_resp.text
        disc_sched_id = (
            SchedulesResponse.model_validate_json(disc_resp.content).schedules[0].schedule_id
        )

        run1 = client.post(
            f"{_SCHEDULES}/{disc_sched_id}/run-now",
            json={"request_id": str(uuid4())},
        )
        occ1_item = _find_schedule(client=client, schedule_id=disc_sched_id).last_occurrence
        assert occ1_item is not None and run1.status_code == status.HTTP_200_OK
        done1 = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=disc_sched_id,
            expected_occurrence_id=occ1_item.occurrence_id,
        )
        assert str(done1.status) == "completed"
        assert done1.result_summary == "Moderator conclusion #1: ship circuit breaker."

        launched_models = disc_creates[0]["models"]
        assert isinstance(launched_models, dict)
        assert launched_models["moderator"]["modelId"] == "claude-opus-4-7"
        assert launched_models["a"]["modelId"] == "gpt-6.2-sol"
        assert launched_models["a"]["personaSkillId"] == "persona-auditor"
        assert launched_models["b"]["modelId"] == "gemini-3.1-pro"
        assert launched_models["c"]["modelId"] == "gpt-6.2-sol"

        run2 = client.post(
            f"{_SCHEDULES}/{disc_sched_id}/run-now",
            json={"request_id": str(uuid4())},
        )
        assert run2.status_code == status.HTTP_200_OK
        occ2_item = _find_schedule(client=client, schedule_id=disc_sched_id).last_occurrence
        assert occ2_item is not None
        done2 = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=disc_sched_id,
            expected_occurrence_id=occ2_item.occurrence_id,
        )
        assert str(done2.status) == "completed"
        second_goal = str(disc_creates[1]["goal"])
        # Orchestration titles the meeting after the first line of the goal.
        first_line, blank_line, header, summary = second_goal.split("\n", 3)
        assert (first_line, blank_line) == (disc_creates[0]["goal"], "")
        assert header.startswith("[직전 회차(")
        assert "Moderator conclusion #1: ship circuit breaker." in summary

        refreshed_disc = _find_schedule(client=client, schedule_id=disc_sched_id)
        assert len(refreshed_disc.recent_occurrences) == 2

        team_state[0] = "retired"
        client.post(f"{_SCHEDULES}/{disc_sched_id}/run-now", json={"request_id": str(uuid4())})
        occ3_item = _find_schedule(client=client, schedule_id=disc_sched_id).last_occurrence
        assert occ3_item is not None
        blocked_retired = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=disc_sched_id,
            expected_occurrence_id=occ3_item.occurrence_id,
        )
        assert str(blocked_retired.status) == "blocked"
        assert blocked_retired.error is not None and "blocked_team_retired" in blocked_retired.error
        assert len(disc_creates) == 2

        team_state[0] = "active"
        member_state[0] = "left"
        client.post(f"{_SCHEDULES}/{disc_sched_id}/run-now", json={"request_id": str(uuid4())})
        occ4_item = _find_schedule(client=client, schedule_id=disc_sched_id).last_occurrence
        assert occ4_item is not None
        blocked_empty = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=disc_sched_id,
            expected_occurrence_id=occ4_item.occurrence_id,
        )
        assert str(blocked_empty.status) == "blocked"
        assert blocked_empty.error is not None and "blocked_team_empty" in blocked_empty.error

        # A page cut at its limit proves nothing about who is missing from it.
        truncated[0] = True
        for listed_id, code in ((team_id, "blocked_team_empty"), (ws_id, "blocked_team_missing")):
            listed_team_id[0] = listed_id
            client.post(f"{_SCHEDULES}/{disc_sched_id}/run-now", json={"request_id": str(uuid4())})
            cut_item = _find_schedule(client=client, schedule_id=disc_sched_id).last_occurrence
            assert cut_item is not None
            cut = _wait_for_schedule_occurrence(
                client=client,
                schedule_id=disc_sched_id,
                expected_occurrence_id=cut_item.occurrence_id,
            )
            assert cut.error is not None and code in cut.error and "cut at 256" in cut.error
        truncated[0] = False
        listed_team_id[0] = team_id
        member_state[0] = "joined"

        chat_resp = client.post(
            _SCHEDULES,
            json={
                "title": "Team Leader Standup",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "created_by_kind": "agent_mcp",
                "inject_prior_summary": True,
                "trigger": {
                    "kind": "cron",
                    "cron_expression": "0 8 * * *",
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": {
                    "kind": "chat",
                    "request": {
                        "thread_id": "leader-standup",
                        "workspace_id": ws_id,
                        "workspace_name": "Core Workspace",
                        "message": "Summarize overnight cluster health",
                    },
                },
            },
        )
        assert chat_resp.status_code == status.HTTP_200_OK, chat_resp.text
        known_before_dag = {
            s.schedule_id
            for s in SchedulesResponse.model_validate_json(chat_resp.content).schedules
        }
        chat_sched_id = next(sid for sid in known_before_dag if sid != disc_sched_id)

        client.post(f"{_SCHEDULES}/{chat_sched_id}/run-now", json={"request_id": str(uuid4())})
        chat_occ1 = _find_schedule(client=client, schedule_id=chat_sched_id).last_occurrence
        assert chat_occ1 is not None
        chat_done1 = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=chat_sched_id,
            expected_occurrence_id=chat_occ1.occurrence_id,
        )
        assert str(chat_done1.status) == "completed"
        first_reply = f"Leader chat summary #1{chat_reply_tail}"
        preview = chat_done1.result_summary
        assert preview is not None and len(preview) <= 2_500
        kept, _, mark = preview.rpartition("\n")
        assert first_reply.startswith(kept)
        assert mark == f"[길이 한도로 잘림: 전체 {len(first_reply)}자 중 앞 {len(kept)}자만 남김]"
        assert chat_runs[0]["model_id"] == "gpt-6.2-astra"
        assert chat_runs[0]["provider"] == "codex"

        client.post(f"{_SCHEDULES}/{chat_sched_id}/run-now", json={"request_id": str(uuid4())})
        chat_occ2 = _find_schedule(client=client, schedule_id=chat_sched_id).last_occurrence
        assert chat_occ2 is not None
        chat_done2 = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=chat_sched_id,
            expected_occurrence_id=chat_occ2.occurrence_id,
        )
        assert str(chat_done2.status) == "completed"
        assert f"결론 요약]\n{first_reply}\n\n[이번 회차 목표]" in str(chat_runs[1]["prompt"])

        runs_before_sync_failure = len(chat_runs)
        runner_config_fail[0] = True
        client.post(f"{_SCHEDULES}/{chat_sched_id}/run-now", json={"request_id": str(uuid4())})
        blocked_sync_occurrence = _find_schedule(
            client=client,
            schedule_id=chat_sched_id,
        ).last_occurrence
        assert blocked_sync_occurrence is not None
        blocked_sync = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=chat_sched_id,
            expected_occurrence_id=blocked_sync_occurrence.occurrence_id,
        )
        assert str(blocked_sync.status) == "blocked"
        assert blocked_sync.execution_id is None
        assert (
            blocked_sync.error is not None and "No execution was dispatched" in blocked_sync.error
        )
        assert len(chat_runs) == runs_before_sync_failure
        runner_config_fail[0] = False

        suffixed_h1 = client.get(
            f"/diagnostics/console/chat/leader-standup-{chat_occ1.occurrence_id[-8:]}"
        )
        suffixed_h2 = client.get(
            f"/diagnostics/console/chat/leader-standup-{chat_occ2.occurrence_id[-8:]}"
        )
        assert "Leader chat summary #1" in suffixed_h1.text
        assert "Leader chat summary #2" in suffixed_h2.text

        dag_resp = client.post(
            _SCHEDULES,
            json={
                "title": "Team DAG Verification",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "once",
                    "run_at_ms": now_epoch_ms() + 86_400_000,
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="ask_for_approval",
                ),
            },
        )
        assert dag_resp.status_code == status.HTTP_200_OK, dag_resp.text
        dag_sched_id = next(
            s.schedule_id
            for s in SchedulesResponse.model_validate_json(dag_resp.content).schedules
            if s.schedule_id not in known_before_dag
        )
        client.post(f"{_SCHEDULES}/{dag_sched_id}/run-now", json={"request_id": str(uuid4())})
        dag_occ = _find_schedule(client=client, schedule_id=dag_sched_id).last_occurrence
        assert dag_occ is not None
        dag_done = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=dag_sched_id,
            expected_occurrence_id=dag_occ.occurrence_id,
        )
        assert str(dag_done.status) == "completed"
        assert dag_launches[0]["teamId"] == team_id
        assert "organizationId" not in dag_launches[0]
        assert dag_done.result_summary == "Settled 3 verification nodes cleanly."


def _workspace_organization_reply(
    *, workspace_id: str, organization_id: str
) -> tuple[int, JsonObject]:
    """Build the multi-org workspace read naming an ACTIVE Organization of a project workspace."""
    return status.HTTP_200_OK, {
        "workspaceId": workspace_id,
        "organizations": [
            {
                "organization": {
                    "organizationId": organization_id,
                    "displayName": "Project Org",
                    "purpose": "",
                    "state": "ACTIVE",
                    "revision": 1,
                    "orchestrator": {
                        "profileId": str(uuid4()),
                        "participationId": str(uuid4()),
                        "displayName": None,
                        "cliEngine": None,
                        "modelId": None,
                        "reasoningEffort": None,
                    },
                    "createdAtMs": 1_700_000_000_000,
                    "updatedAtMs": 1_700_000_000_000,
                    "workspaceId": workspace_id,
                },
                "activity": {
                    "runningRuns": 0,
                    "openMissions": 0,
                    "openGovernance": 0,
                    "dispatchedTurns": 0,
                },
                "latestWorkTitle": "Project Org",
                "hasActiveWork": False,
                "activeTeamCount": 1,
                "totalMemberCount": 2,
            }
        ],
    }


def _native_ledger_payload(
    *,
    organization_id: str,
    workspace_id: str,
    orchestrator_profile_id: str,
    team_id: str,
    team_state: str,
    leadership_state: str,
    leader: tuple[str, str],
    members: list[tuple[str, str, str | None]],
    member_persona_skill_id: str | None,
) -> JsonObject:
    """Build a native Organization ledger with one Team; leader is (participationId, profileId)."""
    is_led = leadership_state == "ACTIVE"
    return {
        "organization": {
            "organizationId": organization_id,
            "displayName": "Research Org",
            "purpose": "Project-independent research",
            "state": "ACTIVE",
            "revision": 1,
            "orchestrator": {
                "profileId": orchestrator_profile_id,
                "participationId": str(uuid4()),
                "displayName": "Org Orchestrator",
            },
            "createdAtMs": 1_700_000_000_000,
            "updatedAtMs": 1_700_000_000_000,
            "workspaceId": workspace_id,
        },
        "capacity": {
            "teamsUsed": 1,
            "teamsLimit": 4,
            "agentsUsed": len(members) + 1,
            "agentsLimit": 12,
            "teamMembersLimit": 8,
        },
        "teams": [
            {
                "team": {
                    "teamId": team_id,
                    "workspaceId": organization_id,
                    "name": "Research Team",
                    "purpose": "Research lane",
                    "state": team_state,
                    "revision": 2,
                    "createdBy": {
                        "key": "operator",
                        "displayName": "Operator",
                        "participationId": None,
                        "profileId": None,
                        "participantId": None,
                        "sessionId": None,
                    },
                    "createdAtMs": 1_700_000_001_000,
                    "updatedAtMs": 1_700_000_001_000,
                    "formedAtMs": 1_700_000_001_000,
                },
                "maxMembers": 8,
                "leadership": {
                    "state": leadership_state,
                    "leaderParticipationId": leader[0] if is_led else None,
                    "leaderProfileId": leader[1] if is_led else None,
                    "revision": 1,
                    "basis": "MERIT_SELECTED" if is_led else "CREATED",
                    "updatedAtMs": 1_700_000_001_000,
                },
                "members": [
                    {
                        "workspaceId": organization_id,
                        "teamId": team_id,
                        "participationId": participation_id,
                        "profileId": profile_id,
                        "displayName": None,
                        "role": role,
                        "personaSkillId": member_persona_skill_id,
                        "state": "joined",
                        "revision": 1,
                        "joinedAtMs": 1_700_000_001_000,
                        "leftAtMs": None,
                    }
                    for participation_id, profile_id, role in members
                ],
            }
        ],
    }


def test_native_organization_team_schedules_resolve_from_ledger_without_fallback(
    tmp_path: Path,
) -> None:
    """Verify native team validation, ledger-only roster/coordinator, fail-closed blocking, DAG body."""
    builder = ScheduledTestBuilder(root=tmp_path)
    ws_id, loc_id, org_id, team_id = (str(uuid4()) for _ in range(4))
    orchestrator_prof, leader_prof, member_a_prof, member_b_prof = (str(uuid4()) for _ in range(4))
    leader_part = str(uuid4())
    dag_run_id = str(uuid4())
    scope_dict = {
        "workspace_id": ws_id,
        "workspace_revision": 1,
        "locator": {"location_id": loc_id, "expected_revision": 1, "relative_root": "repo"},
    }
    locator = expected_forge_locator(scope=ForgeWorkspaceScope.model_validate(scope_dict))
    profile_models = {
        orchestrator_prof: ("Org Orchestrator", "codex", "gpt-6.2-astra"),
        leader_prof: ("Chief Researcher", "claude", "claude-opus-4-7"),
        member_a_prof: ("Security Auditor", "codex", "gpt-6.2-sol"),
        member_b_prof: ("Systems Builder", "agy", "gemini-3.1-pro"),
    }
    ledger_state: dict[str, str] = {
        "team": "active",
        "leadership": "ACTIVE",
        "status": "ok",
        "create": "ok",
    }
    refusals: dict[str, tuple[int, str]] = {
        "SEAT_PERSONA_UNAVAILABLE": (
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "seat a: persona skill persona-from-ledger is unavailable",
        ),
        "INVALID_INPUT": (
            status.HTTP_400_BAD_REQUEST,
            "Skill instruction exceeds the 16000-token per-skill limit.",
        ),
    }
    seen_paths: list[str] = []
    disc_creates: list[JsonObject] = []
    dag_launches: list[JsonObject] = []

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        seen_paths.append(path)
        if request.method == "GET" and path == f"/internal/v1/workspaces/{ws_id}/organizations":
            reply_status, reply = _workspace_organization_reply(
                workspace_id=ws_id, organization_id=org_id
            )
            return httpx.Response(reply_status, json=reply)
        if request.method == "GET" and path == f"/internal/v1/organizations/{org_id}/ledger":
            if ledger_state["status"] != "ok":
                return httpx.Response(
                    status.HTTP_404_NOT_FOUND,
                    json={
                        "code": "ORGANIZATION_NOT_FOUND",
                        "message": "organization is not registered",
                        "retryable": False,
                    },
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json=_native_ledger_payload(
                    organization_id=org_id,
                    workspace_id=ws_id,
                    orchestrator_profile_id=orchestrator_prof,
                    team_id=team_id,
                    team_state=ledger_state["team"],
                    leadership_state=ledger_state["leadership"],
                    leader=(leader_part, leader_prof),
                    members=[
                        (leader_part, leader_prof, "Lead"),
                        (str(uuid4()), member_a_prof, "Reviewer"),
                        (str(uuid4()), member_b_prof, None),
                    ],
                    member_persona_skill_id="persona-from-ledger",
                ),
            )
        if request.method == "GET" and path.startswith("/internal/v1/agent-profiles/"):
            prof_id = path.rsplit("/", 1)[-1]
            name, engine, model = profile_models[prof_id]
            return httpx.Response(
                status.HTTP_200_OK,
                json=_profile_payload(
                    profile_id=prof_id,
                    display_name=name,
                    cli_engine=engine,
                    preferred_model=model,
                    persona_skill_id="persona-from-profile",
                    now_ms=now_ms,
                ),
            )
        if path == "/v1/discussions" or path.startswith("/v1/discussions/disc-native-"):
            if request.method == "POST" and ledger_state["create"] in refusals:
                refused_status, message = refusals[ledger_state["create"]]
                return httpx.Response(
                    refused_status,
                    json={"code": ledger_state["create"], "message": message, "retryable": False},
                )
            if request.method == "POST":
                disc_creates.append(json.loads(request.content.decode("utf-8")))
            doc = session_wire(session_id=f"disc-native-{len(disc_creates)}")
            doc["workspaceId"] = ws_id
            doc["status"] = "completed"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            created = status.HTTP_201_CREATED if request.method == "POST" else status.HTTP_200_OK
            return httpx.Response(created, json=doc)
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            result: JsonObject = (
                {
                    "entries": [
                        {
                            "location_id": loc_id,
                            "display_name": "local",
                            "state": "enabled",
                            "revision": 1,
                        }
                    ]
                }
                if cmd["op"] == "location.list"
                else {
                    "location_id": loc_id,
                    "location_revision": 1,
                    "entries": [
                        {
                            "status": "registered",
                            "locator": locator,
                            "display_name": "repo",
                            "workspace": {
                                "workspace_id": ws_id,
                                "workspace_revision": 1,
                                "location_id": loc_id,
                                "root_path_base64": "L3RtcC9yZXBv",
                                "root_fingerprint": "a" * 32,
                                "created_at_ms": now_ms - 10_000,
                                "updated_at_ms": now_ms,
                            },
                        }
                    ],
                }
            )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": cmd["request_id"],
                    "ok": True,
                    "result": result,
                },
            )
        if request.method == "POST" and path == f"/v1/workspaces/{ws_id}/dag-runs/launch":
            dag_launches.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=ws_id,
                        dag_run_id=dag_run_id,
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "members": [],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{ws_id}/dag-runs/{dag_run_id}":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=ws_id,
                        dag_run_id=dag_run_id,
                        state="SETTLED",
                        created_at_ms=now_ms,
                    ),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE",
                    "terminalDisposition": "DELIVERED",
                    "terminalSummary": "Native team DAG settled.",
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    def run_and_wait(*, client: TestClient, schedule_id: str) -> ScheduledOccurrenceItem:
        client.post(f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())})
        queued = _find_schedule(client=client, schedule_id=schedule_id).last_occurrence
        assert queued is not None
        return _wait_for_schedule_occurrence(
            client=client, schedule_id=schedule_id, expected_occurrence_id=queued.occurrence_id
        )

    disc_payload: dict[str, JsonValue] = {
        "title": "Native Team Research Council",
        "workspace_id": ws_id,
        "workspace_name": "General",
        "skill_package_id": None,
        "team_id": team_id,
        "team_name": "Research Team",
        "organization_id": org_id,
        "created_by_kind": "agent_mcp",
        "inject_prior_summary": False,
        "trigger": {"kind": "cron", "cron_expression": "0 9 * * 1", "timezone": "Asia/Seoul"},
        "frequency_label": None,
        "organizer_profile_id": None,
        "organizer_name": None,
        "organizer_role": None,
        "source_session_id": None,
        "escalation_reason": None,
        "action": _discussion_action_payload(workspace_id=ws_id, goal="Rank research bets"),
    }
    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        invalid_targets: dict[str, dict[str, JsonValue]] = {
            "organization_without_team": {**disc_payload, "team_id": None},
            "non_canonical_organization": {**disc_payload, "organization_id": org_id.upper()},
        }
        for case_id, payload in invalid_targets.items():
            rejected = client.post(_SCHEDULES, json=payload)
            assert rejected.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, case_id
        foreign_targets: dict[str, dict[str, JsonValue]] = {
            "organization_of_another_project": {**disc_payload, "organization_id": str(uuid4())},
            "organization_without_project": {
                **disc_payload,
                "workspace_id": None,
                "action": _discussion_action_payload(workspace_id=None, goal="Rank research bets"),
            },
        }
        for case_id, payload in foreign_targets.items():
            refused = client.post(_SCHEDULES, json=payload)
            assert refused.status_code == status.HTTP_409_CONFLICT, (case_id, refused.text)
            assert refused.json()["code"] == "SCHEDULE_ORGANIZATION_NOT_IN_PROJECT", case_id
        assert client.get(_SCHEDULES).json()["schedules"] == []

        created = client.post(_SCHEDULES, json=disc_payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        disc_sched = SchedulesResponse.model_validate_json(created.content).schedules[0]
        assert (disc_sched.organization_id, disc_sched.team_id) == (org_id, team_id)
        assert str(disc_sched.approval_state) == "approved"

        led = run_and_wait(client=client, schedule_id=disc_sched.schedule_id)
        assert str(led.status) == "completed", led.error
        led_models = disc_creates[0]["models"]
        assert isinstance(led_models, dict)
        assert led_models["moderator"]["modelId"] == "claude-opus-4-7"
        assert led_models["moderator"]["label"] == "Chief Researcher · Lead"
        assert [led_models[k]["modelId"] for k in ("a", "b")] == ["gpt-6.2-sol", "gemini-3.1-pro"]
        assert [led_models[k]["personaSkillId"] for k in ("moderator", "a", "b")] == [
            "persona-from-ledger"
        ] * 3

        ledger_state["leadership"] = "LEADERLESS"
        leaderless = run_and_wait(client=client, schedule_id=disc_sched.schedule_id)
        assert str(leaderless.status) == "completed", leaderless.error
        orch_models = disc_creates[1]["models"]
        assert isinstance(orch_models, dict)
        assert orch_models["moderator"]["modelId"] == "gpt-6.2-astra"
        assert orch_models["moderator"]["personaSkillId"] == "persona-from-profile"
        assert [orch_models[k]["modelId"] for k in ("a", "b", "c")] == [
            "claude-opus-4-7",
            "gpt-6.2-sol",
            "gemini-3.1-pro",
        ]

        for code, (_, message) in refusals.items():
            ledger_state["create"] = code
            refused_create = run_and_wait(client=client, schedule_id=disc_sched.schedule_id)
            assert (str(refused_create.status), refused_create.error) == ("blocked", message)

        ledger_state["team"] = "retired"
        retired = run_and_wait(client=client, schedule_id=disc_sched.schedule_id)
        assert str(retired.status) == "blocked"
        assert retired.error is not None and "blocked_team_retired" in retired.error

        ledger_state["team"], ledger_state["status"] = "active", "missing"
        unreadable = run_and_wait(client=client, schedule_id=disc_sched.schedule_id)
        assert str(unreadable.status) == "blocked"
        assert unreadable.error is not None and "blocked_org_ledger" in unreadable.error
        assert "ORGANIZATION_NOT_FOUND" in unreadable.error
        assert len(disc_creates) == 2
        # Runs resolve the team from the Organization ledger only, never a workspace roster.
        assert not [
            p
            for p in seen_paths
            if p.startswith("/internal/v1/workspaces/") and not p.endswith("/organizations")
        ]
        ledger_state["status"] = "ok"

        update_body = {
            key: disc_payload[key]
            for key in (
                "workspace_id",
                "workspace_name",
                "trigger",
                "action",
                "team_id",
                "team_name",
                "frequency_label",
                "skill_package_id",
                "organizer_profile_id",
                "organizer_name",
                "organizer_role",
            )
        }
        orphan_update = client.put(
            f"{_SCHEDULES}/{disc_sched.schedule_id}",
            json={**update_body, "title": "Orphaned", "team_id": None, "organization_id": org_id},
        )
        assert orphan_update.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        foreign_update = client.put(
            f"{_SCHEDULES}/{disc_sched.schedule_id}",
            json={**update_body, "title": "Moved", "organization_id": str(uuid4())},
        )
        assert foreign_update.status_code == status.HTTP_409_CONFLICT, foreign_update.text
        assert foreign_update.json()["code"] == "SCHEDULE_ORGANIZATION_NOT_IN_PROJECT"
        kept_update = client.put(
            f"{_SCHEDULES}/{disc_sched.schedule_id}",
            json={**update_body, "title": "Renamed Council", "organization_id": org_id},
        )
        assert kept_update.status_code == status.HTTP_200_OK, kept_update.text
        renamed = _find_schedule(client=client, schedule_id=disc_sched.schedule_id)
        assert (renamed.title, renamed.organization_id) == ("Renamed Council", org_id)

        dag_created = client.post(
            _SCHEDULES,
            json={
                "title": "Native Team DAG",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "organization_id": org_id,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "once",
                    "run_at_ms": now_epoch_ms() + 86_400_000,
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_name": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="ask_for_approval",
                ),
            },
        )
        assert dag_created.status_code == status.HTTP_200_OK, dag_created.text
        dag_sched_id = next(
            item.schedule_id
            for item in SchedulesResponse.model_validate_json(dag_created.content).schedules
            if item.schedule_id != disc_sched.schedule_id
        )
        dag_done = run_and_wait(client=client, schedule_id=dag_sched_id)
        assert str(dag_done.status) == "completed", dag_done.error
        assert (dag_launches[0]["organizationId"], dag_launches[0]["teamId"]) == (org_id, team_id)

        # Specific team member placing a DAG schedule becomes its coordinator (주최자)
        member_dag_created = client.post(
            _SCHEDULES,
            json={
                "title": "Member-Organized Security DAG",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "team_id": team_id,
                "organization_id": org_id,
                "organizer_profile_id": member_a_prof,
                "created_by_kind": "agent_mcp",
                "trigger": {
                    "kind": "once",
                    "run_at_ms": now_epoch_ms() + 86_400_000,
                    "timezone": "Asia/Seoul",
                },
                "frequency_label": None,
                "team_name": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(tmp_path),
                    approval_mode="ask_for_approval",
                ),
            },
        )
        assert member_dag_created.status_code == status.HTTP_200_OK, member_dag_created.text
        member_dag_item = next(
            item
            for item in SchedulesResponse.model_validate_json(member_dag_created.content).schedules
            if item.title == "Member-Organized Security DAG"
        )
        assert member_dag_item.organizer_profile_id == member_a_prof
        assert member_dag_item.organizer_name == "Security Auditor"
        assert member_dag_item.organizer_role == "Reviewer"
        member_dag_done = run_and_wait(client=client, schedule_id=member_dag_item.schedule_id)
        assert str(member_dag_done.status) == "completed", member_dag_done.error
        assert dag_launches[1]["coordinatorModelId"] == "gpt-6.2-sol"
        assert dag_launches[1]["coordinatorProvider"] == "codex"

        # Disabling the organizer's CLI provider fails closed (blocked) instead of substituting a model
        asyncio.run(
            _set_cli_tool_enabled(
                database_url=builder.database_url,
                tool="codex",
                enabled=False,
            )
        )
        blocked_occ = run_and_wait(client=client, schedule_id=member_dag_item.schedule_id)
        assert str(blocked_occ.status) == "blocked"
        assert (
            blocked_occ.error is not None and "blocked_organizer_cli_disabled" in blocked_occ.error
        )
        assert len(dag_launches) == 2


def test_concurrent_non_blocking_runner_startup_reattach_and_unknown_resolution(
    tmp_path: Path,
) -> None:
    """Verify parallel non-blocking execution, startup monitor re-attach, and /resolve lifecycle."""
    builder = ScheduledTestBuilder(root=tmp_path)
    slow_polling = threading.Event()
    allow_slow_finish = [False]
    conc_created_ms: dict[str, int] = {}

    def concurrent_handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "POST" and path == "/v1/discussions":
            body = json.loads(request.content.decode("utf-8"))
            is_slow = "SLOW_TASK" in str(body.get("goal", ""))
            sess_id = "disc-slow" if is_slow else "disc-fast"
            conc_created_ms[sess_id] = now_ms
            doc = session_wire(session_id=sess_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "running" if is_slow else "completed"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_201_CREATED, json=doc)
        if request.method == "GET" and path == "/v1/discussions/disc-slow/status":
            slow_polling.set()
            slow_status = "completed" if allow_slow_finish[0] else "running"
            return httpx.Response(
                status.HTTP_200_OK,
                json={"sessionId": "disc-slow", "revision": 1, "status": slow_status},
            )
        if request.method == "GET" and path in (
            "/v1/discussions/disc-slow",
            "/v1/discussions/disc-fast",
        ):
            is_slow = path.endswith("disc-slow")
            sess_id = "disc-slow" if is_slow else "disc-fast"
            doc = session_wire(session_id=sess_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = (
                ("completed" if allow_slow_finish[0] else "running") if is_slow else "completed"
            )
            doc["createdAtMs"] = conc_created_ms.get(sess_id, now_ms)
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_200_OK, json=doc)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    due_later = now_epoch_ms() + 86_400_000
    with builder.daemon_client(handler=concurrent_handler, runner_config_handler=None) as client:
        slow_req: dict[str, JsonValue] = {
            "title": "Slow Discussion",
            "workspace_id": None,
            "workspace_name": "Core Workspace",
            "skill_package_id": None,
            "trigger": {"kind": "once", "run_at_ms": due_later, "timezone": "Asia/Seoul"},
            "action": _discussion_action_payload(
                workspace_id=None,
                goal="SLOW_TASK long discussion",
            ),
            "escalation_reason": None,
            "frequency_label": None,
            "organization_id": None,
            "organizer_name": None,
            "organizer_profile_id": None,
            "organizer_role": None,
            "source_session_id": None,
            "team_id": None,
            "team_name": None,
        }
        slow_id = (
            SchedulesResponse.model_validate_json(client.post(_SCHEDULES, json=slow_req).content)
            .schedules[0]
            .schedule_id
        )

        fast_req: dict[str, JsonValue] = {
            "title": "Fast Discussion",
            "workspace_id": None,
            "workspace_name": "Core Workspace",
            "skill_package_id": None,
            "trigger": {"kind": "once", "run_at_ms": due_later, "timezone": "Asia/Seoul"},
            "frequency_label": None,
            "team_id": None,
            "team_name": None,
            "organization_id": None,
            "organizer_profile_id": None,
            "organizer_name": None,
            "organizer_role": None,
            "source_session_id": None,
            "escalation_reason": None,
            "action": _discussion_action_payload(
                workspace_id=None,
                goal="FAST_TASK quick discussion",
            ),
        }
        fast_id = next(
            s.schedule_id
            for s in SchedulesResponse.model_validate_json(
                client.post(_SCHEDULES, json=fast_req).content
            ).schedules
            if s.schedule_id != slow_id
        )

        client.post(f"{_SCHEDULES}/{slow_id}/run-now", json={"request_id": str(uuid4())})
        assert slow_polling.wait(timeout=3.0)

        client.post(f"{_SCHEDULES}/{fast_id}/run-now", json={"request_id": str(uuid4())})
        fast_done = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=fast_id,
            timeout_seconds=3.0,
            expected_occurrence_id=None,
        )
        assert str(fast_done.status) == "completed"
        slow_mid = _find_schedule(client=client, schedule_id=slow_id).last_occurrence
        assert slow_mid is not None and str(slow_mid.status) in {"run_created", "running"}

        allow_slow_finish[0] = True
        slow_done = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=slow_id,
            timeout_seconds=3.0,
            expected_occurrence_id=None,
        )
        assert str(slow_done.status) == "completed"

    # Startup re-attach of interrupted RUNNING discussion & ACTIVE DAG + dispatch_unknown /resolve
    reattach_dir = tmp_path / "reattach"
    reattach_dir.mkdir()
    r_builder = ScheduledTestBuilder(root=reattach_dir)
    ws_id, loc_id = str(uuid4()), str(uuid4())
    disc_sess_id = "disc-reattach-live"
    dag_run_id = str(uuid4())
    disc_polls = [0]
    dag_polls = [0]

    def reattach_handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "GET" and path == f"/v1/discussions/{disc_sess_id}/status":
            polled_status = "completed" if disc_polls[0] >= 1 else "running"
            return httpx.Response(
                status.HTTP_200_OK,
                json={"sessionId": disc_sess_id, "revision": 1, "status": polled_status},
            )
        if request.method == "GET" and path == f"/v1/discussions/{disc_sess_id}":
            disc_polls[0] += 1
            settled = disc_polls[0] >= 2
            doc = session_wire(session_id=disc_sess_id)
            doc["workspaceId"] = ws_id
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "completed" if settled else "running"
            doc["createdAtMs"] = now_ms - 5_000
            doc["updatedAtMs"] = now_ms
            if settled:
                doc["turns"] = [
                    _discussion_turn_payload(
                        turn_seq=1,
                        role="moderator",
                        model="gpt-6.2-astra",
                        text="Re-attached discussion completed cleanly.",
                        now_ms=now_ms,
                    )
                ]
            return httpx.Response(status.HTTP_200_OK, json=doc)
        if request.method == "GET" and path == f"/v1/workspaces/{ws_id}/dag-runs/{dag_run_id}":
            dag_polls[0] += 1
            settled = dag_polls[0] >= 2
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=ws_id,
                        dag_run_id=dag_run_id,
                        state="SETTLED" if settled else "ACTIVE",
                        created_at_ms=now_ms - 5_000,
                    ),
                    "members": [
                        member_payload(
                            dag_run_id=dag_run_id,
                            workspace_id=ws_id,
                            member_state="WAITING" if settled else "WORKING",
                            roster_name="coordinator",
                        )
                    ],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE" if settled else "RUNNING",
                    "terminalDisposition": "DELIVERED" if settled else None,
                    "terminalSummary": "Re-attached DAG settled cleanly." if settled else None,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    with r_builder.client() as seed_client:
        d_resp = seed_client.post(
            _SCHEDULES,
            json={
                "title": "Interrupted Discussion",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "trigger": {"kind": "once", "run_at_ms": due_later, "timezone": "Asia/Seoul"},
                "frequency_label": None,
                "team_id": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _discussion_action_payload(workspace_id=ws_id, goal="Survive restart"),
            },
        )
        d_sched_id = SchedulesResponse.model_validate_json(d_resp.content).schedules[0].schedule_id
        seed_client.post(f"{_SCHEDULES}/{d_sched_id}/run-now", json={"request_id": str(uuid4())})
        d_occ = _find_schedule(client=seed_client, schedule_id=d_sched_id).last_occurrence
        assert d_occ is not None

        g_resp = seed_client.post(
            _SCHEDULES,
            json={
                "title": "Interrupted DAG",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "skill_package_id": None,
                "trigger": {"kind": "once", "run_at_ms": due_later, "timezone": "Asia/Seoul"},
                "frequency_label": None,
                "team_id": None,
                "team_name": None,
                "organization_id": None,
                "organizer_profile_id": None,
                "organizer_name": None,
                "organizer_role": None,
                "source_session_id": None,
                "escalation_reason": None,
                "action": _dag_action_payload(
                    workspace_id=ws_id,
                    location_id=loc_id,
                    host_path=str(reattach_dir),
                    approval_mode="ask_for_approval",
                ),
            },
        )
        g_sched_id = next(
            s.schedule_id
            for s in SchedulesResponse.model_validate_json(g_resp.content).schedules
            if s.schedule_id != d_sched_id
        )
        seed_client.post(f"{_SCHEDULES}/{g_sched_id}/run-now", json={"request_id": str(uuid4())})
        g_occ = _find_schedule(client=seed_client, schedule_id=g_sched_id).last_occurrence
        assert g_occ is not None

    async def _seed_inflight_rows() -> None:
        db = r_builder.database()
        try:
            async with db.create_session() as session:
                await session.execute(
                    update(ScheduledOccurrenceORM)
                    .where(ScheduledOccurrenceORM.occurrence_id == d_occ.occurrence_id)
                    .values(
                        status="running",
                        claim_token=str(uuid4()),
                        execution_id=disc_sess_id,
                        dispatch_started_at_ms=now_epoch_ms() - 6_000,
                    )
                )
                await session.execute(
                    update(ScheduledOccurrenceORM)
                    .where(ScheduledOccurrenceORM.occurrence_id == g_occ.occurrence_id)
                    .values(
                        status="run_created",
                        claim_token=str(uuid4()),
                        execution_id=dag_run_id,
                        dispatch_started_at_ms=now_epoch_ms() - 6_000,
                    )
                )
                await session.commit()
        finally:
            await db.dispose()

    asyncio.run(_seed_inflight_rows())

    with r_builder.daemon_client(
        handler=reattach_handler, runner_config_handler=None
    ) as restarted_daemon:
        settled_disc = _wait_for_schedule_occurrence(
            client=restarted_daemon,
            schedule_id=d_sched_id,
            expected_occurrence_id=d_occ.occurrence_id,
        )
        settled_dag = _wait_for_schedule_occurrence(
            client=restarted_daemon,
            schedule_id=g_sched_id,
            expected_occurrence_id=g_occ.occurrence_id,
        )
        assert str(settled_disc.status) == "completed"
        assert settled_disc.result_summary == "Re-attached discussion completed cleanly."
        assert str(settled_dag.status) == "completed"
        assert settled_dag.result_summary == "Re-attached DAG settled cleanly."

    # Verify dispatch_unknown blocks this schedule until explicitly resolved.
    unk_dir = tmp_path / "unknown"
    unk_dir.mkdir()
    u_builder = ScheduledTestBuilder(root=unk_dir)
    with u_builder.client() as client:

        async def read_occurrences(*, schedule_id: str) -> list[ScheduledOccurrenceORM]:
            database = u_builder.database()
            try:
                await database.ensure_schema()
                async with database.create_session() as session:
                    rows = list(
                        await session.scalars(
                            select(ScheduledOccurrenceORM).where(
                                ScheduledOccurrenceORM.schedule_id == schedule_id
                            )
                        )
                    )
                return rows
            finally:
                await database.dispose()

        cron_req = u_builder.request(due_ms=due_later, thread_id="cron-unk")
        cron_req["trigger"] = {
            "kind": "cron",
            "cron_expression": "0 * * * *",
            "timezone": "Asia/Seoul",
        }
        c_resp = client.post(_SCHEDULES, json=cron_req)
        c_sched = SchedulesResponse.model_validate_json(c_resp.content).schedules[0]
        assert c_sched.next_run_at_ms is not None
        first_due = c_sched.next_run_at_ms

        assert asyncio.run(u_builder.admit(now_ms=first_due)) == 1
        occ_first = _find_schedule(client=client, schedule_id=c_sched.schedule_id).last_occurrence
        assert occ_first is not None
        claimed = ClaimedOccurrence(
            builder=u_builder, occurrence_id=occ_first.occurrence_id, handler=no_upstream
        )
        uncertain_turn = asyncio.run(
            u_builder.persist_receipt(
                thread_id="cron-unk",
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                error_code=ConsoleChatErrorCodeEnum.CLI_TIMEOUT,
            )
        )
        reported = claimed.report(
            report_status="dispatch_unknown",
            execution_id=uncertain_turn,
            error="Lost runner connection",
        )
        assert reported is not None

        # Manual run-now remains fail-closed (409) while dispatch_unknown is unacknowledged
        assert (
            client.post(
                f"{_SCHEDULES}/{c_sched.schedule_id}/run-now",
                json={"request_id": str(uuid4())},
            ).status_code
            == status.HTTP_409_CONFLICT
        )

        # Operator resolves dispatch_unknown -> failed; 404 on missing, 409 on replay
        assert (
            client.post(
                f"{_RUNS}/occ-missing/resolve",
                json={"resolution": "mark_failed", "note": "missing"},
            ).status_code
            == status.HTTP_404_NOT_FOUND
        )
        second_due = first_due + 3_600_000
        isolated_request = u_builder.request(due_ms=second_due, thread_id="isolated-cron")
        isolated_request["title"] = "Independent schedule"
        isolated_response = client.post(_SCHEDULES, json=isolated_request)
        assert isolated_response.status_code == status.HTTP_200_OK, isolated_response.text
        isolated_schedule = next(
            schedule
            for schedule in SchedulesResponse.model_validate_json(
                isolated_response.content
            ).schedules
            if schedule.title == "Independent schedule"
        )

        skipped_tick_count = 11
        for tick_index in range(1, skipped_tick_count + 1):
            tick_due = first_due + tick_index * 3_600_000
            expected_admitted = 2 if tick_index == 1 else 1
            assert asyncio.run(u_builder.admit(now_ms=tick_due)) == expected_admitted
            assert asyncio.run(u_builder.admit(now_ms=tick_due)) == 0

            schedule_view = _find_schedule(client=client, schedule_id=c_sched.schedule_id)
            latest_skipped = schedule_view.recent_occurrences[0]
            assert str(latest_skipped.status) == "skipped"
            assert latest_skipped.due_at_ms == tick_due
            if tick_index == 1:
                isolated_view = _find_schedule(
                    client=client, schedule_id=isolated_schedule.schedule_id
                )
                assert isolated_view.last_occurrence is not None
                assert str(isolated_view.last_occurrence.status) == "waiting_executor"

        history = _find_schedule(client=client, schedule_id=c_sched.schedule_id)
        assert history.last_occurrence is not None
        assert history.last_occurrence.occurrence_id == occ_first.occurrence_id
        assert str(history.last_occurrence.status) == "dispatch_unknown"
        assert len(history.recent_occurrences) == 10
        assert all(
            occurrence.occurrence_id != occ_first.occurrence_id
            for occurrence in history.recent_occurrences
        )
        assert (
            client.post(
                f"{_SCHEDULES}/{c_sched.schedule_id}/run-now",
                json={"request_id": str(uuid4())},
            ).status_code
            == status.HTTP_409_CONFLICT
        )

        rows_after_ticks = asyncio.run(read_occurrences(schedule_id=c_sched.schedule_id))
        skipped_rows = [row for row in rows_after_ticks if row.status == "skipped"]
        due_rows = [row for row in rows_after_ticks if row.trigger_key.startswith("due:")]
        assert len(skipped_rows) == skipped_tick_count
        assert len(due_rows) == skipped_tick_count + 1
        assert len({row.trigger_key for row in due_rows}) == len(due_rows)

        # The old unresolved receipt stays addressable from last_occurrence and can be resolved.
        unresolved_id = history.last_occurrence.occurrence_id
        resolved = client.post(
            f"{_RUNS}/{unresolved_id}/resolve",
            json={"resolution": "mark_failed", "note": "Verified runner never applied change"},
        )
        assert resolved.status_code == status.HTTP_200_OK, resolved.text
        assert (
            client.post(
                f"{_RUNS}/{unresolved_id}/resolve",
                json={"resolution": "mark_completed", "note": None},
            ).status_code
            == status.HTTP_409_CONFLICT
        )
        rows_after_resolution = asyncio.run(read_occurrences(schedule_id=c_sched.schedule_id))
        resolved_row = next(
            row for row in rows_after_resolution if row.occurrence_id == unresolved_id
        )
        assert resolved_row.status == "failed"
        assert sum(row.status == "skipped" for row in rows_after_resolution) == skipped_tick_count

        # Only the next scheduled tick is admitted after resolution; skipped ticks stay skipped.
        resolved_view = _find_schedule(client=client, schedule_id=c_sched.schedule_id)
        next_due = resolved_view.next_run_at_ms
        assert next_due is not None
        assert next_due == first_due + (skipped_tick_count + 1) * 3_600_000
        assert asyncio.run(u_builder.admit(now_ms=next_due)) == 1
        assert asyncio.run(u_builder.admit(now_ms=next_due)) == 0
        next_occurrence = _find_schedule(
            client=client, schedule_id=c_sched.schedule_id
        ).last_occurrence
        assert next_occurrence is not None
        assert str(next_occurrence.status) == "waiting_executor"
        assert next_occurrence.due_at_ms == next_due
        rows_after_next_tick = asyncio.run(read_occurrences(schedule_id=c_sched.schedule_id))
        assert sum(row.status == "skipped" for row in rows_after_next_tick) == skipped_tick_count
        assert sum(row.status == "waiting_executor" for row in rows_after_next_tick) == 1


def test_discussion_schedule_handoff_route_and_mcp_schedule_tools(tmp_path: Path) -> None:
    """Verify POST /discussions/{id}/schedule-handoff proxy and all 5 MCP schedule tools."""
    builder = ScheduledTestBuilder(root=tmp_path)
    ws_id, loc_id, team_id = str(uuid4()), str(uuid4()), str(uuid4())
    native_org_id, native_team_id = str(uuid4()), str(uuid4())
    ceo_profile_id, member_profile_id = str(uuid4()), str(uuid4())
    scope_dict = {
        "workspace_id": ws_id,
        "workspace_revision": 1,
        "locator": {
            "location_id": loc_id,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    locator = expected_forge_locator(scope=ForgeWorkspaceScope.model_validate(scope_dict))
    handoff_calls: list[JsonObject] = []
    find_failures: list[tuple[int, str]] = []
    mcp_profiles = {
        ceo_profile_id: ("Team-Orchestrator", "claude", "claude-fable-5-2"),
        member_profile_id: ("Alpha Architect", "agy", "gemini-4-neon"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "GET" and path == f"/internal/v1/workspaces/{ws_id}/organizations":
            reply_status, reply = _workspace_organization_reply(
                workspace_id=ws_id, organization_id=native_org_id
            )
            return httpx.Response(reply_status, json=reply)
        if request.method == "GET" and path == f"/internal/v1/organizations/{native_org_id}/ledger":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_native_ledger_payload(
                    organization_id=native_org_id,
                    workspace_id=ws_id,
                    orchestrator_profile_id=ceo_profile_id,
                    team_id=native_team_id,
                    team_state="active",
                    leadership_state="LEADERLESS",
                    leader=None,
                    members=[(str(uuid4()), member_profile_id, "Alpha Strategy")],
                    member_persona_skill_id=None,
                ),
            )
        if request.method == "GET" and path.startswith("/internal/v1/agent-profiles/"):
            prof_id = path.rsplit("/", 1)[-1]
            if prof_id in mcp_profiles:
                name, engine, model = mcp_profiles[prof_id]
                return httpx.Response(
                    status.HTTP_200_OK,
                    json=_profile_payload(
                        profile_id=prof_id,
                        display_name=name,
                        cli_engine=engine,
                        preferred_model=model,
                        now_ms=now_ms,
                    ),
                )
        if request.method == "POST" and path == "/v1/discussions/disc-handoff-99/schedule-handoff":
            body: JsonObject = (
                json.loads(request.content.decode("utf-8")) if request.content else {}
            )
            handoff_calls.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessionId": "disc-handoff-99",
                    "moderatorModel": "gpt-6.2-astra",
                    "scheduleTitle": "Weekly Security Council Follow-up",
                    "recommendedActionKind": "discussion",
                    "triggerKind": "cron",
                    "cronExpression": "0 9 * * 1",
                    "offsetMinutes": None,
                    "agendaPrompt": "Verify zero regressions on OAuth PKCE boundaries.",
                    "discussionMaxRounds": 3,
                    "dagWriteAccess": False,
                    "injectPriorSummary": True,
                    "requiresCeoApproval": False,
                    "escalationReason": None,
                    "generatedAtMs": now_ms,
                },
            )
        if path == "/api/v1/commands/workspace.find":
            request_id = json.loads(request.content)["request_id"]
            if find_failures:
                return forge_failure_reply(failure=find_failures[0], request_id=request_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {
                        "location_id": loc_id,
                        "location_revision": 1,
                        "entries": [
                            {
                                "status": "registered",
                                "locator": locator,
                                "display_name": "repo",
                                "workspace": {
                                    "workspace_id": ws_id,
                                    "workspace_revision": 1,
                                    "location_id": loc_id,
                                    "root_path_base64": "L3RtcC9yZXBv",
                                    "root_fingerprint": "a" * 32,
                                    "created_at_ms": now_ms - 10_000,
                                    "updated_at_ms": now_ms,
                                },
                            }
                        ],
                    },
                },
            )
        if request.method == "GET" and path == f"/internal/v1/workspaces/{ws_id}/teams":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "items": [
                        {
                            "teamId": team_id,
                            "workspaceId": ws_id,
                            "name": "Core Team",
                            "purpose": "Weekly OKR review",
                            "state": "active",
                            "revision": 1,
                            "createdAtMs": now_ms - 10_000,
                            "updatedAtMs": now_ms,
                            "formedAtMs": now_ms - 10_000,
                        }
                    ],
                    "truncated": False,
                },
            )
        if (
            request.method == "GET"
            and path == f"/internal/v1/workspaces/{ws_id}/teams/{team_id}/members"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "items": [
                        {
                            "participationId": str(uuid4()),
                            "profileId": None,
                            "role": "leader",
                            "state": "joined",
                            "revision": 1,
                            "joinedAtMs": now_ms - 5_000,
                            "leftAtMs": None,
                        },
                        {
                            "participationId": str(uuid4()),
                            "profileId": None,
                            "role": "worker",
                            "state": "joined",
                            "revision": 1,
                            "joinedAtMs": now_ms - 5_000,
                            "leftAtMs": None,
                        },
                    ],
                    "truncated": False,
                },
            )
        if request.method == "POST" and path == "/v1/discussions":
            doc = session_wire(session_id="disc-mcp-executed")
            doc["workspaceId"] = ws_id
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "completed"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_201_CREATED, json=doc)
        if request.method == "GET" and path == "/v1/discussions/disc-mcp-executed":
            doc = session_wire(session_id="disc-mcp-executed")
            doc["workspaceId"] = ws_id
            doc["workspaceName"] = "Core Workspace"
            doc["status"] = "completed"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_200_OK, json=doc)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        handoff_resp = client.post(
            "/diagnostics/console/discussions/disc-handoff-99/schedule-handoff",
            json={"additionalInstructions": "Schedule every Monday morning"},
        )
        assert handoff_resp.status_code == status.HTTP_200_OK, handoff_resp.text
        parsed_handoff = DiscussionScheduleHandoffResponse.model_validate_json(handoff_resp.content)
        assert parsed_handoff.session_id == "disc-handoff-99"
        assert str(parsed_handoff.recommended_action_kind) == "discussion"
        assert parsed_handoff.cron_expression == "0 9 * * 1"
        assert handoff_calls == [{"additionalInstructions": "Schedule every Monday morning"}]

        mcp_headers = _issue_mcp_bearer_headers(client=client)

        # Standalone schedule without organizer_profile_id or explicit model MUST fail closed
        is_err_no_model, no_model_msg = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={
                "title": "Missing Model Standalone",
                "action_kind": "chat",
                "prompt": "Should fail closed without default model",
                "offset_minutes": 30,
            },
        )
        assert is_err_no_model
        assert "기본 모델이 없습니다" in no_model_msg

        is_err, disc_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={
                "title": "MCP Weekly Team Discussion",
                "action_kind": "discussion",
                "prompt": "Audit weekly OKR progress",
                "trigger_kind": "cron",
                "cron_expression": "0 9 * * 1",
                "workspace_id": ws_id,
                "workspace_name": "Core Workspace",
                "team_id": team_id,
                "team_name": "Core Team",
                "source_session_id": "disc-handoff-99",
                "provider": "claude",
                "model_id": "claude-sonnet-5-5",
                "effect": "high",
            },
        )
        assert not is_err, disc_json
        mcp_disc = ScheduledJobItem.model_validate_json(disc_json)
        assert str(mcp_disc.created_by_kind) == "agent_mcp"
        assert str(mcp_disc.approval_state) == "approved"
        assert mcp_disc.enabled is True
        assert mcp_disc.team_id == team_id

        dag_args: JsonObject = {
            "title": "MCP Hourly Write DAG",
            "action_kind": "dag",
            "prompt": "Run automated formatting check",
            "trigger_kind": "cron",
            "cron_expression": "0 * * * *",
            "workspace_id": ws_id,
            "workspace_path": str(tmp_path),
            "dag_write_access": True,
            "provider": "claude",
            "model_id": "claude-sonnet-5-5",
            "effect": "high",
        }
        # Only Forge's own "not registered" reads as a missing scope.
        for failure, expected in (
            ((409, "WORKSPACE_NOT_REGISTERED"), "Could not resolve registered Forge scope"),
            ((409, "FORGE_UNAVAILABLE"), "rejected (409 FORGE_UNAVAILABLE)"),
        ):
            find_failures[:] = [failure]
            refused, refusal = _call_mcp_tool(
                client=client,
                headers=mcp_headers,
                name="heterarchy_create_schedule",
                arguments=dag_args,
            )
            assert refused and expected in refusal, (failure, refusal)
        find_failures.clear()

        # The fixture always answers with ws_id, so asking for another workspace must be refused.
        refused, refusal = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={**dag_args, "workspace_id": str(uuid4())},
        )
        assert refused and "forge_invalid_payload" in refusal, refusal

        is_err_dag, dag_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments=dag_args,
        )
        assert not is_err_dag, dag_json
        mcp_dag = ScheduledJobItem.model_validate_json(dag_json)
        assert str(mcp_dag.approval_state) == "approved"
        assert mcp_dag.enabled is True

        is_err_esc, esc_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={
                "title": "MCP Full Access Chat",
                "action_kind": "chat",
                "prompt": "Inspect system sockets",
                "offset_minutes": 30,
                "full_access": True,
                "provider": "claude",
                "model_id": "claude-sonnet-5-5",
                "effect": "high",
            },
        )
        assert not is_err_esc, esc_json
        mcp_esc = ScheduledJobItem.model_validate_json(esc_json)
        assert str(mcp_esc.approval_state) == "pending_ceo_approval"
        assert mcp_esc.enabled is False

        # Agent cannot self-approve a pending_ceo_approval schedule via heterarchy_update_schedule
        is_err_bypass, bypass_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_update_schedule",
            arguments={
                "schedule_id": mcp_esc.schedule_id,
                "full_access": False,
                "enabled": True,
            },
        )
        assert not is_err_bypass, bypass_json
        bypass_item = ScheduledJobItem.model_validate_json(bypass_json)
        assert str(bypass_item.approval_state) == "pending_ceo_approval"
        assert bypass_item.enabled is False

        # Updating an approved write DAG to < 60m cron escalates it to pending_ceo_approval
        is_err_upd_dag, upd_dag_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_update_schedule",
            arguments={
                "schedule_id": mcp_dag.schedule_id,
                "cron_expression": "*/15 * * * *",
            },
        )
        assert not is_err_upd_dag, upd_dag_json
        upd_dag_item = ScheduledJobItem.model_validate_json(upd_dag_json)
        assert str(upd_dag_item.approval_state) == "pending_ceo_approval"
        assert upd_dag_item.enabled is False

        # Filter listing via heterarchy_list_schedules
        is_err_list, list_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_list_schedules",
            arguments={"team_id": team_id, "approval_state": "approved"},
        )
        assert not is_err_list, list_json
        listed = json.loads(list_json)
        assert len(listed) == 1 and listed[0]["schedule_id"] == mcp_disc.schedule_id
        assert listed[0]["organization_id"] is None

        # Native Organization team target: accepted, returned, filtered, and paired with team_id
        native_args: JsonObject = {
            "title": "MCP Native Team Full Access Chat",
            "workspace_id": ws_id,
            "action_kind": "chat",
            "prompt": "Inspect research sandboxes",
            "offset_minutes": 30,
            "full_access": True,
            "team_id": native_team_id,
            "organization_id": native_org_id,
        }
        is_err_orphan, _ = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={**native_args, "team_id": None},
        )
        assert is_err_orphan
        is_err_native, native_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments=native_args,
        )
        assert not is_err_native, native_json
        mcp_native = ScheduledJobItem.model_validate_json(native_json)
        assert (mcp_native.organization_id, mcp_native.team_id) == (native_org_id, native_team_id)
        assert str(mcp_native.approval_state) == "pending_ceo_approval"
        assert mcp_native.enabled is False

        # Team member placing a schedule becomes the pinned organizer (주최자) with their own model
        is_err_member_org, member_org_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={
                "title": "MCP Member-Hosted Alpha Check",
                "workspace_id": ws_id,
                "action_kind": "chat",
                "prompt": "Check 1m alpha signal",
                "offset_minutes": 45,
                "team_id": native_team_id,
                "organization_id": native_org_id,
                "organizer_profile_id": member_profile_id,
            },
        )
        assert not is_err_member_org, member_org_json
        mcp_member_org = ScheduledJobItem.model_validate_json(member_org_json)
        assert mcp_member_org.organizer_profile_id == member_profile_id
        assert mcp_member_org.organizer_name == "Alpha Architect"
        assert mcp_member_org.organizer_role == "Alpha Strategy"
        assert mcp_member_org.action is not None and mcp_member_org.action.kind == "chat"
        assert mcp_member_org.action.request.model_id == "gemini-4-neon"
        assert str(mcp_member_org.action.request.provider) == "agy"

        # Outsider organizer_profile_id not in the Organization is rejected fail-closed
        is_err_outsider, outsider_msg = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_create_schedule",
            arguments={
                "title": "Outsider Schedule Attempt",
                "workspace_id": ws_id,
                "action_kind": "chat",
                "prompt": "Should fail",
                "offset_minutes": 45,
                "team_id": native_team_id,
                "organization_id": native_org_id,
                "organizer_profile_id": str(uuid4()),
            },
        )
        assert is_err_outsider
        assert "blocked_organizer_not_in_org" in outsider_msg

        is_err_org_list, org_list_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_list_schedules",
            arguments={"organization_id": native_org_id},
        )
        assert not is_err_org_list, org_list_json
        assert {item["schedule_id"] for item in json.loads(org_list_json)} == {
            mcp_native.schedule_id,
            mcp_member_org.schedule_id,
        }
        is_err_clear_team, _ = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_update_schedule",
            arguments={"schedule_id": mcp_native.schedule_id, "team_id": ""},
        )
        assert is_err_clear_team
        is_err_foreign, foreign_text = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_update_schedule",
            arguments={"schedule_id": mcp_native.schedule_id, "organization_id": str(uuid4())},
        )
        assert is_err_foreign and "SCHEDULE_ORGANIZATION_NOT_IN_PROJECT" in foreign_text
        is_err_clear_org, clear_org_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_update_schedule",
            arguments={"schedule_id": mcp_native.schedule_id, "organization_id": ""},
        )
        assert not is_err_clear_org, clear_org_json
        legacy_item = ScheduledJobItem.model_validate_json(clear_org_json)
        assert (legacy_item.organization_id, legacy_item.team_id) == (None, native_team_id)
        assert str(legacy_item.approval_state) == "pending_ceo_approval"

        # Trigger approved schedule via heterarchy_run_schedule_now and wait for daemon completion
        is_err_run, run_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_run_schedule_now",
            arguments={"schedule_id": mcp_disc.schedule_id},
        )
        assert not is_err_run, run_json
        queued_occ = ScheduledOccurrenceItem.model_validate_json(run_json)
        settled_mcp = _wait_for_schedule_occurrence(
            client=client,
            schedule_id=mcp_disc.schedule_id,
            expected_occurrence_id=queued_occ.occurrence_id,
        )
        assert str(settled_mcp.status) == "completed"

        # Delete schedule via heterarchy_delete_schedule
        is_err_del, del_json = _call_mcp_tool(
            client=client,
            headers=mcp_headers,
            name="heterarchy_delete_schedule",
            arguments={"schedule_id": mcp_esc.schedule_id},
        )
        assert not is_err_del, del_json
        assert json.loads(del_json) == {"deleted": True, "schedule_id": mcp_esc.schedule_id}
        assert parse_qs(urlsplit("http://local?ok=1").query)["ok"] == ["1"]


def test_saved_participants_keep_assistants_and_skills_when_reseated() -> None:
    """Reseating a saved roster keeps each seat's assistant and skills in both layouts."""
    participants: list[JsonValue] = [
        {
            "participantId": participant_id,
            "displayName": participant_id,
            "role": role,
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "high",
            "personaId": None,
            "moderatorSystemPromptId": None,
            "attachedSkills": [f"{participant_id}-skill"],
            "referenceScope": None,
            "assistantCount": 1 if role == "debater" else 0,
            "assistant": {
                "id": "gpt-6.1-terra",
                "label": None,
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "attachedSkills": ["assistant-skill"],
            }
            if role == "debater"
            else None,
        }
        for participant_id, role in (("chair", "moderator"), ("d1", "debater"), ("d2", "debater"))
    ]
    request = CreateDiscussionRequest.model_validate(
        {
            "goal": "Keep the roster",
            "requestId": None,
            "presetId": None,
            "maxRounds": None,
            "models": None,
            "participants": participants,
            "workspaceId": None,
            "workspaceName": None,
            "workspacePath": None,
        }
    )
    moderator, debaters = configured_discussion_seats(request=request)
    small = discussion_request_with_seats(
        request=request, moderator_seat=moderator, debater_seats=list(debaters)
    )
    persona_seats = [
        DiscussionSeatSpecInputSchema.model_validate(
            {**seat.model_dump(by_alias=True), "personaSkillId": f"persona-{idx}"}
        )
        for idx, seat in enumerate([moderator, *debaters * 3])
    ]
    large = discussion_request_with_seats(
        request=request, moderator_seat=persona_seats[0], debater_seats=persona_seats[1:]
    )
    assert small.models is not None and large.participants is not None
    assert small.models.moderator.attached_skills == ["chair-skill"]
    serialized = validate_and_serialize_discussion_participants(participants=large.participants)
    assert [seat["personaSkillId"] for seat in serialized if isinstance(seat, dict)] == [
        f"persona-{idx}" for idx in range(7)
    ]
    for seat in (small.models.a, *large.participants[1:]):
        assert seat.assistant_count == 1
        assert seat.assistant is not None
        assert seat.assistant.attached_skills == ["assistant-skill"]
        assert seat.attached_skills in (["d1-skill"], ["d2-skill"])
