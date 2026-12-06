"""Schedule admission, execution authority, and honest source receipt regression tests."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.console.application.hub.schedule.console_schedule_swarm_executor import (
    _format_launch_prompt,
    _resolve_terminal_report,
)
from app.console.application.hub.schedule.console_schedule_swarm_scope_app import (
    expected_forge_locator,
)
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceResponse,
    PendingScheduleRunsResponse,
    ScheduledOccurrenceItem,
    SchedulesResponse,
)
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.types.base_types import JsonObject
from tests.console.test_discussion_v02_contracts import _minimal_session_response
from tests.orchestration.test_swarm_runs import channel_payload, member_payload, run_payload
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.scheduled_test_builder import ScheduledTestBuilder

_SCHEDULES = "/diagnostics/console/schedules"
_RUNS = "/diagnostics/console/schedule-runs"


def test_manual_admission_replay_and_racing_desktops_grant_only_once(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    with builder.client() as client:
        response = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        assert response.status_code == status.HTTP_200_OK, response.text
        schedule = SchedulesResponse.model_validate_json(response.content).schedules[0]
        request = {"request_id": str(uuid4())}
        first = client.post(f"{_SCHEDULES}/{schedule.schedule_id}/run-now", json=request)
        assert first.status_code == status.HTTP_200_OK, first.text
        occurrence = (
            SchedulesResponse.model_validate_json(first.content).schedules[0].last_occurrence
        )
        assert occurrence is not None
        assert occurrence.status == "waiting_executor"
        assert occurrence.execution_id is None
        repeated = client.post(f"{_SCHEDULES}/{schedule.schedule_id}/run-now", json=request)
        repeated_occurrence = (
            SchedulesResponse.model_validate_json(repeated.content).schedules[0].last_occurrence
        )
        assert repeated_occurrence is not None
        assert repeated_occurrence.occurrence_id == occurrence.occurrence_id
        pending = PendingScheduleRunsResponse.model_validate_json(
            client.get(f"{_RUNS}/pending").content
        )
        assert len(pending.runs) == 1
        assert pending.runs[0].workspace_id is None

        claim_path = f"{_RUNS}/{occurrence.occurrence_id}/claim"
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(client.post, claim_path, json={"executor_id": str(uuid4())})
                for _ in range(2)
            ]
            claims = []
            for future in futures:
                claim_response = future.result()
                assert claim_response.status_code == status.HTTP_200_OK, claim_response.text
                claims.append(
                    ClaimScheduleOccurrenceResponse.model_validate_json(claim_response.content)
                )
        assert sum(claim.claimed for claim in claims) == 1
        assert sum(claim.claim_token is not None for claim in claims) == 1
        replay = client.post(claim_path, json={"executor_id": str(uuid4())})
        assert not ClaimScheduleOccurrenceResponse.model_validate_json(replay.content).claimed


def test_completed_requires_exact_source_receipt_and_cannot_be_downgraded(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    with builder.client() as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        admitted = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        occurrence = (
            SchedulesResponse.model_validate_json(admitted.content).schedules[0].last_occurrence
        )
        assert occurrence is not None
        claim_response = client.post(
            f"{_RUNS}/{occurrence.occurrence_id}/claim", json={"executor_id": str(uuid4())}
        )
        claim = ClaimScheduleOccurrenceResponse.model_validate_json(claim_response.content)
        assert claim.claimed and claim.claim_token is not None
        report_path = f"{_RUNS}/{occurrence.occurrence_id}/report"
        report = {
            "claim_token": claim.claim_token,
            "status": "completed",
            "execution_id": "invented-turn",
            "error": None,
        }
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT
        unrelated = asyncio.run(builder.persist_receipt(thread_id="another-thread"))
        report["execution_id"] = unrelated
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT
        turn_id = asyncio.run(builder.persist_receipt())
        report["execution_id"] = turn_id
        completed = client.post(report_path, json=report)
        assert completed.status_code == status.HTTP_200_OK, completed.text
        result = ScheduledOccurrenceItem.model_validate_json(completed.content)
        assert result.status == "completed" and result.execution_id == turn_id
        assert client.post(report_path, json=report).status_code == status.HTTP_200_OK
        report["status"] = "running"
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT


def test_unknown_outcome_blocks_new_manual_occurrence_across_restart(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    with builder.client() as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        admitted = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        occurrence = (
            SchedulesResponse.model_validate_json(admitted.content).schedules[0].last_occurrence
        )
        assert occurrence is not None
        claim = ClaimScheduleOccurrenceResponse.model_validate_json(
            client.post(
                f"{_RUNS}/{occurrence.occurrence_id}/claim", json={"executor_id": str(uuid4())}
            ).content
        )
        assert claim.claim_token is not None
        uncertain_turn = asyncio.run(
            builder.persist_receipt(
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                error_code=ConsoleChatErrorCodeEnum.CLI_TIMEOUT,
            )
        )
        reported = client.post(
            f"{_RUNS}/{occurrence.occurrence_id}/report",
            json={
                "claim_token": claim.claim_token,
                "status": "dispatch_unknown",
                "execution_id": uncertain_turn,
                "error": "Reply was lost after sending",
            },
        )
        assert reported.status_code == status.HTTP_200_OK, reported.text
    with builder.client() as restarted:
        rows = SchedulesResponse.model_validate_json(restarted.get(_SCHEDULES).content).schedules
        assert rows[0].last_occurrence is not None
        assert rows[0].last_occurrence.status == "dispatch_unknown"
        assert (
            restarted.post(
                f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
            ).status_code
            == status.HTTP_409_CONFLICT
        )
        assert not PendingScheduleRunsResponse.model_validate_json(
            restarted.get(f"{_RUNS}/pending").content
        ).runs


def test_once_due_and_pause_do_not_grant_an_early_or_paused_execution(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    due = now_epoch_ms() + 86_400_000
    with builder.client() as client:
        response = client.post(_SCHEDULES, json=builder.request(due_ms=due))
        assert response.status_code == status.HTTP_200_OK, response.text
        schedule_id = (
            SchedulesResponse.model_validate_json(response.content).schedules[0].schedule_id
        )
        assert asyncio.run(builder.admit(now_ms=due - 1)) == 0
        assert asyncio.run(builder.admit(now_ms=due)) == 1
        assert asyncio.run(builder.admit(now_ms=due + 60_000)) == 0
        pending = PendingScheduleRunsResponse.model_validate_json(
            client.get(f"{_RUNS}/pending").content
        )
        assert len(pending.runs) == 1
        occurrence_id = pending.runs[0].occurrence.occurrence_id
        assert (
            client.patch(f"{_SCHEDULES}/{schedule_id}", json={"enabled": False}).status_code
            == status.HTTP_200_OK
        )
        claim = client.post(f"{_RUNS}/{occurrence_id}/claim", json={"executor_id": str(uuid4())})
        assert claim.status_code == status.HTTP_200_OK, claim.text
        assert not ClaimScheduleOccurrenceResponse.model_validate_json(claim.content).claimed
        assert (
            client.post(
                f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
            ).status_code
            == status.HTTP_409_CONFLICT
        )


def test_legacy_metadata_and_forwarded_calls_never_authorize_execution(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    asyncio.run(builder.insert_legacy())
    with builder.client() as client:
        schedules = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules
        assert schedules[0].action is None and not schedules[0].enabled
        assert asyncio.run(builder.admit(now_ms=now_epoch_ms())) == 0
        legacy = client.post(
            f"{_SCHEDULES}/legacy-schedule/run-now", json={"request_id": str(uuid4())}
        )
        assert legacy.status_code == status.HTTP_409_CONFLICT
        forbidden = client.post(
            _SCHEDULES,
            json=builder.request(due_ms=now_epoch_ms() + 86_400_000),
            headers={"x-forwarded-for": "203.0.113.7"},
        )
        assert forbidden.status_code == status.HTTP_403_FORBIDDEN


def test_two_timer_instances_admit_only_one_due_occurrence(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    due = now_epoch_ms() + 86_400_000

    async def concurrent_ticks() -> list[int]:
        return list(await asyncio.gather(builder.admit(now_ms=due), builder.admit(now_ms=due)))

    with builder.client() as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=due))
        assert created.status_code == status.HTTP_200_OK, created.text
        assert sum(asyncio.run(concurrent_ticks())) == 1
        pending = PendingScheduleRunsResponse.model_validate_json(
            client.get(f"{_RUNS}/pending").content
        )
        assert len(pending.runs) == 1


@pytest.mark.parametrize(
    ("terminal_source_status", "terminal_report_status"),
    [("completed", "completed"), ("partial", "failed")],
)
def test_discussion_reports_follow_real_source_lifecycle(
    tmp_path: Path, terminal_source_status: str, terminal_report_status: str
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    source = _minimal_session_response(session_id="scheduled-discussion-source")
    source["workspaceId"] = None
    source["workspaceName"] = "General"

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "GET"
            and request.url.path == "/v1/discussions/scheduled-discussion-source"
        ):
            source["createdAtMs"] = now_epoch_ms()
            source["updatedAtMs"] = now_epoch_ms()
            return httpx.Response(status.HTTP_200_OK, json=source)
        return httpx.Response(
            status.HTTP_404_NOT_FOUND, json={"error": "unexpected upstream request"}
        )

    client_builder = (
        GatewayTestClientBuilder()
        .with_database_url(value=builder.database_url)
        .with_handler(handler=handler)
    )
    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["action"] = {
        "kind": "discussion",
        "request": {
            "goal": "Inspect the scheduled task",
            "workspaceId": None,
            "workspaceName": "General",
            "requestId": str(uuid4()),
        },
    }
    with client_builder.build_client() as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        admitted = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        occurrence = (
            SchedulesResponse.model_validate_json(admitted.content).schedules[0].last_occurrence
        )
        assert occurrence is not None
        claim = ClaimScheduleOccurrenceResponse.model_validate_json(
            client.post(
                f"{_RUNS}/{occurrence.occurrence_id}/claim", json={"executor_id": str(uuid4())}
            ).content
        )
        assert claim.claimed and claim.claim_token is not None
        report_path = f"{_RUNS}/{occurrence.occurrence_id}/report"
        report = {
            "claim_token": claim.claim_token,
            "status": "run_created",
            "execution_id": "scheduled-discussion-source",
            "error": None,
        }
        started = client.post(report_path, json=report)
        assert started.status_code == status.HTTP_200_OK, started.text
        report["status"] = "completed"
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT
        report["status"] = "running"
        running = client.post(report_path, json=report)
        assert running.status_code == status.HTTP_200_OK, running.text
        source["status"] = terminal_source_status
        report["status"] = terminal_report_status
        ended = client.post(report_path, json=report)
        assert ended.status_code == status.HTTP_200_OK, ended.text
        assert (
            ScheduledOccurrenceItem.model_validate_json(ended.content).status
            == terminal_report_status
        )


def test_missed_cron_ticks_coalesce_without_hiding_unresolved_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    creation_time = int(datetime(2040, 1, 1, tzinfo=UTC).timestamp() * 1000)
    monkeypatch.setattr(
        "app.console.application.hub.schedule.console_schedule_intent_app.now_epoch_ms",
        lambda: creation_time,
    )
    payload = builder.request(due_ms=creation_time)
    payload["trigger"] = {"kind": "cron", "cron_expression": "* * * * *", "timezone": "Asia/Seoul"}
    with builder.client() as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule = SchedulesResponse.model_validate_json(created.content).schedules[0]
        assert schedule.next_run_at_ms is not None
        delayed_tick = schedule.next_run_at_ms + 6 * 3_600_000
        assert asyncio.run(builder.admit(now_ms=delayed_tick)) == 1
        after = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules[0]
        assert after.next_run_at_ms is not None and after.next_run_at_ms > delayed_tick
        assert after.last_occurrence is not None
        original_occurrence_id = after.last_occurrence.occurrence_id
        next_delayed_tick = after.next_run_at_ms + 6 * 3_600_000
        assert asyncio.run(builder.admit(now_ms=next_delayed_tick)) == 1
        latest = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules[0]
        assert latest.next_run_at_ms is not None and latest.next_run_at_ms > next_delayed_tick
        assert latest.last_occurrence is not None
        assert latest.last_occurrence.occurrence_id == original_occurrence_id
        pending = PendingScheduleRunsResponse.model_validate_json(
            client.get(f"{_RUNS}/pending").content
        )
        assert len(pending.runs) == 1


def test_swarm_receipts_use_source_snapshot_and_do_not_confuse_active_with_running(
    tmp_path: Path,
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    workspace_id, location_id, run_id = str(uuid4()), str(uuid4()), str(uuid4())
    source_state = ["ACTIVE"]

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "GET"
            and request.url.path == f"/v1/workspaces/{workspace_id}/swarms/{run_id}"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        swarm_run_id=run_id,
                        state=source_state[0],
                        created_at_ms=now_epoch_ms(),
                    ),
                    "channels": [],
                    "members": [],
                    "subscriptions": [],
                    "pendingDoorbells": [],
                    "verdicts": [],
                },
            )
        return httpx.Response(
            status.HTTP_404_NOT_FOUND, json={"error": "unexpected upstream request"}
        )

    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["workspace_id"] = workspace_id
    payload["action"] = {
        "kind": "swarm",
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
            "mode": {"kind": "STANDALONE", "hybridTarget": None},
            "count": 1,
            "provider": "codex",
            "model_id": "gpt-6-astra",
            "effect": "high",
            "prompt": "Inspect the scheduled task",
            "approval_mode": "ask_for_approval",
            "agent_slots": [],
            "excluded_model_ids": [],
            "workspace_host_path": str(tmp_path),
            "staged_dag_waves": False,
            "autonomous_coordinator": True,
            "authority": {
                "writer_lease_id": str(uuid4()),
                "expected_lease_revision": 1,
                "participant_id": str(uuid4()),
            },
        },
    }
    client_builder = (
        GatewayTestClientBuilder()
        .with_database_url(value=builder.database_url)
        .with_handler(handler=handler)
    )
    with client_builder.build_client() as client:
        action = payload["action"]
        assert isinstance(action, dict)
        action_request = action["request"]
        assert isinstance(action_request, dict)
        authority = action_request["authority"]
        assert isinstance(authority, dict)
        authority["expected_lease_revision"] = "1"
        invalid = client.post(_SCHEDULES, json=payload)
        assert invalid.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        authority["expected_lease_revision"] = 1
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        admitted = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        occurrence = (
            SchedulesResponse.model_validate_json(admitted.content).schedules[0].last_occurrence
        )
        assert occurrence is not None
        claim = ClaimScheduleOccurrenceResponse.model_validate_json(
            client.post(
                f"{_RUNS}/{occurrence.occurrence_id}/claim", json={"executor_id": str(uuid4())}
            ).content
        )
        assert claim.claimed and claim.claim_token is not None
        report_path = f"{_RUNS}/{occurrence.occurrence_id}/report"
        report = {
            "claim_token": claim.claim_token,
            "status": "run_created",
            "execution_id": run_id,
            "error": None,
        }
        started = client.post(report_path, json=report)
        assert started.status_code == status.HTTP_200_OK, started.text
        report["status"] = "running"
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT
        report["status"] = "completed"
        assert client.post(report_path, json=report).status_code == status.HTTP_409_CONFLICT
        source_state[0] = "SETTLED"
        completed = client.post(report_path, json=report)
        assert completed.status_code == status.HTTP_200_OK, completed.text
        assert ScheduledOccurrenceItem.model_validate_json(completed.content).status == "completed"


@pytest.mark.parametrize("case", ["seoul", "spring_gap", "fall_fold"])
def test_cron_timezone_and_dst_semantics(case: str) -> None:
    fixtures = {
        "seoul": (
            "0 9 * * *",
            "Asia/Seoul",
            "2026-11-30T00:00:00+00:00",
            "2026-12-01T00:00:00+00:00",
        ),
        "spring_gap": (
            "30 2 * * *",
            "America/New_York",
            "2026-03-08T06:00:00+00:00",
            "2026-03-09T06:30:00+00:00",
        ),
        "fall_fold": (
            "30 1 * * *",
            "America/New_York",
            "2026-11-01T05:30:00+00:00",
            "2026-11-02T06:30:00+00:00",
        ),
    }
    expression, timezone, after, expected = fixtures[case]
    result = next_cron_run_at_ms(
        expression=expression,
        timezone=timezone,
        after_ms=int(datetime.fromisoformat(after).timestamp() * 1000),
    )
    assert datetime.fromtimestamp(result / 1000, UTC) == datetime.fromisoformat(expected)


def _wait_for_terminal_occurrence(
    client: TestClient,
    *,
    timeout_seconds: float = 4.0,
) -> ScheduledOccurrenceItem:
    deadline = time.monotonic() + timeout_seconds
    terminal = {"completed", "failed", "blocked", "dispatch_unknown", "skipped"}
    while time.monotonic() < deadline:
        rows = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules
        if rows and rows[0].last_occurrence is not None:
            occ = rows[0].last_occurrence
            if str(occ.status) in terminal:
                return occ
        time.sleep(0.03)
    raise AssertionError("Timed out waiting for background schedule daemon to reach terminal state")


def test_daemon_executes_scheduled_chat_without_desktop_client(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    runner_calls: list[JsonObject] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content.decode("utf-8"))
            runner_calls.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": body["run_id"],
                    "execution_status": "completed",
                    "reply": "Executed directly by Gateway daemon",
                    "latency_ms": 9,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with builder.daemon_client(handler=handler) as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        triggered = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now",
            json={"request_id": str(uuid4())},
        )
        assert triggered.status_code == status.HTTP_200_OK, triggered.text
        final = _wait_for_terminal_occurrence(client=client)
        assert str(final.status) == "completed"
        assert final.execution_id is not None
        assert len(runner_calls) == 1
        history = client.get("/diagnostics/console/chat/scheduled-thread")
        assert history.status_code == status.HTTP_200_OK
        assert "Executed directly by Gateway daemon" in history.text


def test_daemon_executes_scheduled_discussion_without_desktop_client(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    session_id = "disc-daemon-01"
    poll_count = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        if request.method == "POST" and request.url.path == "/v1/discussions":
            doc = _minimal_session_response(session_id=session_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "General"
            doc["status"] = "running"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_201_CREATED, json=doc)
        if request.method == "GET" and request.url.path == f"/v1/discussions/{session_id}":
            poll_count[0] += 1
            doc = _minimal_session_response(session_id=session_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "General"
            doc["status"] = "completed" if poll_count[0] >= 3 else "running"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_200_OK, json=doc)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["action"] = {
        "kind": "discussion",
        "request": {
            "goal": "Audit scheduled subsystem reliability",
            "workspaceId": None,
            "workspaceName": "General",
            "requestId": str(uuid4()),
            "models": {
                "a": {
                    "id": "gpt-6.2-sol",
                    "provider": "codex",
                    "modelId": "gpt-6.2-sol",
                    "effect": "high",
                },
                "moderator": {
                    "id": "gpt-6.2-astra",
                    "provider": "codex",
                    "modelId": "gpt-6.2-astra",
                    "effect": "high",
                },
                "b": {
                    "id": "gpt-6.1-terra",
                    "provider": "codex",
                    "modelId": "gpt-6.1-terra",
                    "effect": "high",
                },
            },
        },
    }
    with builder.daemon_client(handler=handler) as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )
        triggered = client.post(
            f"{_SCHEDULES}/{schedule_id}/run-now",
            json={"request_id": str(uuid4())},
        )
        assert triggered.status_code == status.HTTP_200_OK, triggered.text
        final = _wait_for_terminal_occurrence(client=client)
        assert str(final.status) == "completed"
        assert final.execution_id == session_id


def test_daemon_executes_lease_free_readonly_swarm_and_blocks_conflicting_write_lease(
    tmp_path: Path,
) -> None:
    workspace_id = str(uuid4())
    location_id = str(uuid4())
    run_id = str(uuid4())
    channel_id = str(uuid4())
    scope_dict = {
        "workspace_id": workspace_id,
        "workspace_revision": 1,
        "locator": {
            "location_id": location_id,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    locator = expected_forge_locator(scope=ForgeWorkspaceScope.model_validate(scope_dict))
    launch_bodies: list[JsonObject] = []
    disallowed_paths: list[str] = []
    inspect_polls = [0]
    live_conflict = [False]

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            op = cmd["op"]
            req_id = cmd["request_id"]
            if op == "location.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "location_id": location_id,
                                    "display_name": "local",
                                    "state": "enabled",
                                    "revision": 1,
                                }
                            ]
                        },
                    },
                )
            if op == "workspace.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "workspace_id": workspace_id,
                                    "display_name": "repo",
                                    "workspace_revision": 1,
                                    "locator": locator,
                                }
                            ],
                        },
                    },
                )
            if op == "activity.list":
                activities = (
                    [
                        {
                            "activity_id": str(uuid4()),
                            "workspace_id": workspace_id,
                            "state": "open",
                            "liveness": "live",
                            "revision": 1,
                            "created_at_ms": now_ms,
                            "updated_at_ms": now_ms,
                            "lease_owner_id": str(uuid4()),
                            "lease_until_ms": now_ms + 120_000,
                            "lease_revision": 1,
                        }
                    ]
                    if live_conflict[0]
                    else []
                )
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "scope": {
                                "workspace_id": workspace_id,
                                "workspace_revision": 1,
                                "locator": locator,
                            },
                            "activities": activities,
                        },
                    },
                )
        if request.method == "GET" and path == f"/internal/v1/workspaces/{workspace_id}/scopes":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": workspace_id,
                    "scope": {
                        "workspaceId": workspace_id,
                        "locationId": location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 1,
                        "locator": locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": now_ms,
                        "replayed": False,
                    },
                },
            )
        if request.method == "POST" and path == f"/v1/workspaces/{workspace_id}/swarms/launch":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            launch_bodies.append(body)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        swarm_run_id=run_id,
                        title=str(body.get("title", "Scheduled Swarm")),
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "mainChannel": channel_payload(
                        channel_id=channel_id,
                        swarm_run_id=run_id,
                        workspace_id=workspace_id,
                        name="main",
                    ),
                    "members": [
                        member_payload(
                            swarm_run_id=run_id,
                            workspace_id=workspace_id,
                            roster_name="coordinator",
                        )
                    ],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{workspace_id}/swarms/{run_id}":
            inspect_polls[0] += 1
            settled = inspect_polls[0] >= 3
            inspected_run = run_payload(
                workspace_id=workspace_id,
                swarm_run_id=run_id,
                state="SETTLED" if settled else "ACTIVE",
                created_at_ms=now_ms,
            )
            assert isinstance(inspected_run, dict)
            inspected_run["totalTurnsUsed"] = 2 if settled else 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": inspected_run,
                    "channels": [],
                    "members": [
                        member_payload(
                            swarm_run_id=run_id,
                            workspace_id=workspace_id,
                            member_state="WAITING" if settled else "WORKING",
                            roster_name="coordinator",
                        )
                    ],
                    "subscriptions": [],
                    "pendingDoorbells": [],
                    "verdicts": [],
                    "driverStatus": "IDLE" if settled else "RUNNING",
                    "terminalDisposition": "DELIVERED" if settled else None,
                },
            )
        if path.startswith("/internal/v1/agent-profiles") or "/swarms/" in path:
            disallowed_paths.append(f"{request.method} {path}")
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    ro_dir = tmp_path / "ro"
    ro_dir.mkdir()
    ro_builder = ScheduledTestBuilder(root=ro_dir)
    swarm_payload = ro_builder.request(due_ms=now_epoch_ms() + 86_400_000)
    swarm_payload["workspace_id"] = workspace_id
    swarm_payload["action"] = {
        "kind": "swarm",
        "request": {
            "scope": scope_dict,
            "mode": {"kind": "STANDALONE", "hybridTarget": None},
            "authority": None,
            "count": 1,
            "provider": "codex",
            "model_id": "gpt-6-astra",
            "effect": "high",
            "prompt": "Run unattended read-only Swarm inspection",
            "approval_mode": "ask_for_approval",
            "agent_slots": [],
            "excluded_model_ids": [],
            "workspace_host_path": str(tmp_path),
            "staged_dag_waves": False,
            "autonomous_coordinator": True,
        },
    }
    with ro_builder.daemon_client(handler=handler) as client:
        created = client.post(_SCHEDULES, json=swarm_payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        sched_id = SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        client.post(f"{_SCHEDULES}/{sched_id}/run-now", json={"request_id": str(uuid4())})
        final_ro = _wait_for_terminal_occurrence(client=client)
        assert str(final_ro.status) == "completed", final_ro.error
        assert final_ro.execution_id == run_id

    assert len(launch_bodies) == 1
    assert disallowed_paths == []
    assert launch_bodies[0]["executionStyle"] == "AUTONOMOUS"
    assert launch_bodies[0]["approvalMode"] == "read-only"
    assert launch_bodies[0]["coordinatorProvider"] == "codex"
    assert "agentSlots" not in launch_bodies[0]

    live_conflict[0] = True
    rw_dir = tmp_path / "rw"
    rw_dir.mkdir()
    rw_builder = ScheduledTestBuilder(root=rw_dir)
    write_payload = dict(swarm_payload)
    write_action = dict(swarm_payload["action"])  # type: ignore[arg-type]
    write_req = dict(write_action["request"])  # type: ignore[arg-type]
    write_req["approval_mode"] = "approve_for_me"
    write_action["request"] = write_req
    write_payload["action"] = write_action
    with rw_builder.daemon_client(handler=handler) as client:
        created_rw = client.post(_SCHEDULES, json=write_payload)
        assert created_rw.status_code == status.HTTP_200_OK, created_rw.text
        rw_sched_id = (
            SchedulesResponse.model_validate_json(created_rw.content).schedules[0].schedule_id
        )
        client.post(f"{_SCHEDULES}/{rw_sched_id}/run-now", json={"request_id": str(uuid4())})
        final_rw = _wait_for_terminal_occurrence(client=client)
        assert str(final_rw.status) == "blocked"
        assert final_rw.execution_id is None
        assert final_rw.error is not None and "blocked_authority" in final_rw.error
        assert UUID(workspace_id) is not None


@pytest.mark.parametrize(
    (
        "case_id",
        "use_hybrid_mode",
        "staged_dag_waves",
        "autonomous_coordinator",
        "terminal_run_state",
        "terminal_driver_status",
        "terminal_disposition",
        "expected_style",
        "expected_occurrence_status",
    ),
    [
        (
            "claude_staged_candidate_ready",
            False,
            True,
            True,
            "CANDIDATE_READY",
            "IDLE",
            "DELIVERED",
            "STAGED_DAG_WAVES",
            "completed",
        ),
        (
            "manual_roster_aborted",
            False,
            False,
            False,
            "ABORTED",
            "IDLE",
            None,
            "MANUAL_ROSTER",
            "failed",
        ),
        (
            "paused_unsettled_unknown",
            False,
            False,
            True,
            "ACTIVE",
            "PAUSED",
            None,
            "AUTONOMOUS",
            "dispatch_unknown",
        ),
        (
            "hybrid_active_idle_completed",
            True,
            False,
            True,
            "ACTIVE",
            "IDLE",
            None,
            "AUTONOMOUS",
            "completed",
        ),
        (
            "hybrid_active_idle_hold_unresolved_not_completed",
            True,
            False,
            True,
            "ACTIVE",
            "IDLE",
            "HOLD_UNRESOLVED",
            "AUTONOMOUS",
            "dispatch_unknown",
        ),
        (
            "hybrid_active_idle_needs_decision_not_completed",
            True,
            False,
            True,
            "ACTIVE",
            "IDLE",
            "NEEDS_USER_DECISION",
            "AUTONOMOUS",
            "dispatch_unknown",
        ),
    ],
)
def test_thin_scheduled_swarm_executor_maps_styles_slots_and_terminal_states(
    tmp_path: Path,
    case_id: str,
    use_hybrid_mode: bool,
    staged_dag_waves: bool,
    autonomous_coordinator: bool,
    terminal_run_state: str,
    terminal_driver_status: str,
    terminal_disposition: str | None,
    expected_style: str,
    expected_occurrence_status: str,
) -> None:
    assert (
        _format_launch_prompt(prompt="Audit repository", skill_ids=["alpha", "beta"])
        == "$alpha $beta\n\nAudit repository"
    )
    workspace_id, location_id, run_id = str(uuid4()), str(uuid4()), str(uuid4())
    channel_id = str(uuid4())
    goal_id, node_id = str(uuid4()), str(uuid4())
    mode_payload: JsonObject = (
        {
            "kind": "DAG_NODE_HYBRID",
            "hybridTarget": {
                "goalId": goal_id,
                "dagRevision": 1,
                "nodeId": node_id,
                "declaredWriteManifestBlake3Hex": "a" * 64,
            },
        }
        if use_hybrid_mode
        else {"kind": "STANDALONE", "hybridTarget": None}
    )
    scope_dict = {
        "workspace_id": workspace_id,
        "workspace_revision": 1,
        "locator": {
            "location_id": location_id,
            "expected_revision": 1,
            "relative_root": "repo",
        },
    }
    locator = expected_forge_locator(scope=ForgeWorkspaceScope.model_validate(scope_dict))
    captured_launches: list[JsonObject] = []
    inspect_calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            op = cmd["op"]
            req_id = cmd["request_id"]
            if op == "location.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "location_id": location_id,
                                    "display_name": "local",
                                    "state": "enabled",
                                    "revision": 1,
                                }
                            ]
                        },
                    },
                )
            if op == "workspace.list":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "entries": [
                                {
                                    "workspace_id": workspace_id,
                                    "display_name": "repo",
                                    "workspace_revision": 1,
                                    "locator": locator,
                                }
                            ]
                        },
                    },
                )
        if request.method == "GET" and path == f"/internal/v1/workspaces/{workspace_id}/scopes":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": workspace_id,
                    "scope": {
                        "workspaceId": workspace_id,
                        "locationId": location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 1,
                        "locator": locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": now_ms,
                        "replayed": False,
                    },
                },
            )
        if request.method == "POST" and path == f"/v1/workspaces/{workspace_id}/swarms/launch":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            captured_launches.append(body)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        swarm_run_id=run_id,
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "mainChannel": channel_payload(
                        channel_id=channel_id,
                        swarm_run_id=run_id,
                        workspace_id=workspace_id,
                        name="main",
                    ),
                    "members": [],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{workspace_id}/swarms/{run_id}":
            inspect_calls[0] += 1
            settled_phase = inspect_calls[0] >= 3
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        swarm_run_id=run_id,
                        state=terminal_run_state if settled_phase else "ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "channels": [],
                    "members": [],
                    "subscriptions": [],
                    "pendingDoorbells": [],
                    "verdicts": [],
                    "driverStatus": terminal_driver_status if settled_phase else "RUNNING",
                    "terminalDisposition": terminal_disposition if settled_phase else None,
                    "terminalSummary": (
                        "[hold] Verification failed after idle eviction."
                        if settled_phase and terminal_disposition is not None
                        else None
                    ),
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    case_dir = tmp_path / case_id
    case_dir.mkdir()
    builder = ScheduledTestBuilder(root=case_dir)
    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["workspace_id"] = workspace_id
    payload["action"] = {
        "kind": "swarm",
        "request": {
            "scope": scope_dict,
            "mode": mode_payload,
            "authority": None,
            "count": 3,
            "provider": "claude",
            "model_id": "claude-sonnet-5-5",
            "effect": "high",
            "prompt": "Run Claude Code scheduled check",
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
                {
                    "slotIndex": 1,
                    "rosterName": "worker-1",
                    "role": "WORKER",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "medium",
                    "selectionMode": "manual",
                    "selectionReason": None,
                    "writeFiles": ["src/main.py"],
                    "objective": "Inspect repo",
                    "allowSubagents": True,
                },
            ],
            "excluded_model_ids": ["retired-x"],
            "workspace_host_path": str(case_dir),
            "staged_dag_waves": staged_dag_waves,
            "autonomous_coordinator": autonomous_coordinator,
        },
    }
    with builder.daemon_client(handler=handler) as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        sched_id = SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        client.post(f"{_SCHEDULES}/{sched_id}/run-now", json={"request_id": str(uuid4())})
        final = _wait_for_terminal_occurrence(client=client)
        assert str(final.status) == expected_occurrence_status, (case_id, final.error)
        assert final.execution_id == run_id

    assert len(captured_launches) == 1
    launched = captured_launches[0]
    assert launched["executionStyle"] == expected_style
    assert launched["coordinatorProvider"] == "claude"
    assert launched["coordinatorModelId"] == "claude-sonnet-5-5"
    assert launched["excludedModels"] == ["retired-x"]
    assert launched["agentSlots"] == [
        {
            "role": "COORDINATOR",
            "provider": "claude",
            "modelId": "claude-sonnet-5-5",
            "effect": "high",
            "allowSubagents": False,
            "objective": "Lead check",
        },
        {
            "role": "WORKER",
            "provider": "codex",
            "modelId": "gpt-6-luna",
            "effect": "medium",
            "allowSubagents": True,
            "objective": "Inspect repo",
            "writeFiles": ["src/main.py"],
        },
    ]


def test_resolve_terminal_report_rejects_derived_unresolved_dispositions_after_idle() -> None:
    """Verify derived HOLD_UNRESOLVED / NEEDS_USER_DECISION never falsely report COMPLETED."""
    cases: dict[str, tuple[str, str, str | None, str | None, str]] = {
        "hybrid_idle_hold_unresolved": (
            "DAG_NODE_HYBRID",
            "ACTIVE",
            "IDLE",
            "HOLD_UNRESOLVED",
            "dispatch_unknown",
        ),
        "hybrid_idle_needs_decision": (
            "DAG_NODE_HYBRID",
            "ACTIVE",
            "IDLE",
            "NEEDS_USER_DECISION",
            "dispatch_unknown",
        ),
        "standalone_idle_hold_unresolved": (
            "STANDALONE",
            "ACTIVE",
            "IDLE",
            "HOLD_UNRESOLVED",
            "dispatch_unknown",
        ),
        "hybrid_idle_delivered": (
            "DAG_NODE_HYBRID",
            "ACTIVE",
            "IDLE",
            "DELIVERED",
            "completed",
        ),
    }
    for case_id, (mode_kind, run_state, driver_status, disposition, expected) in cases.items():
        report_status, detail = _resolve_terminal_report(
            mode_kind=mode_kind,
            run_state=run_state,
            driver_status=driver_status,
            terminal_disposition=disposition,
        )
        assert report_status.value == expected, case_id
        if expected == "dispatch_unknown":
            assert detail is not None and disposition is not None and disposition in detail, case_id
        else:
            assert detail is None, case_id


def test_delete_schedule_prunes_dependent_occurrences_without_touching_others(
    tmp_path: Path,
) -> None:
    """Deleting a schedule must atomically remove its scheduled_occurrences rows."""
    builder = ScheduledTestBuilder(root=tmp_path)
    due = now_epoch_ms() + 86_400_000
    with builder.client() as client:
        first_id = (
            SchedulesResponse.model_validate_json(
                client.post(_SCHEDULES, json=builder.request(due_ms=due)).content
            )
            .schedules[0]
            .schedule_id
        )
        second_resp = SchedulesResponse.model_validate_json(
            client.post(
                _SCHEDULES, json=builder.request(due_ms=due, thread_id="scheduled-thread-2")
            ).content
        )
        second_id = next(s.schedule_id for s in second_resp.schedules if s.schedule_id != first_id)
        assert asyncio.run(builder.admit(now_ms=due)) == 2

        deleted = client.delete(f"{_SCHEDULES}/{first_id}")
        assert deleted.status_code == status.HTTP_200_OK, deleted.text

    async def _count_occurrences() -> tuple[int, int]:
        database = builder.database()
        try:
            async with database.create_session() as session:
                first_count = await session.scalar(
                    text("SELECT count(*) FROM scheduled_occurrences WHERE schedule_id = :sid"),
                    {"sid": first_id},
                )
                second_count = await session.scalar(
                    text("SELECT count(*) FROM scheduled_occurrences WHERE schedule_id = :sid"),
                    {"sid": second_id},
                )
                return (int(first_count or 0), int(second_count or 0))
        finally:
            await database.dispose()

    assert asyncio.run(_count_occurrences()) == (0, 1)
