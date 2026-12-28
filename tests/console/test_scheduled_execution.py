"""Schedule admission, execution authority, and honest source receipt regression tests."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.console.application.dag_run.console_dag_run_context_app import expected_forge_locator
from app.console.application.hub.schedule import console_schedule_reconciler_app
from app.console.application.hub.schedule.console_schedule_dag_launch_app import (
    _format_launch_prompt,
)
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.hub.console_schedule_schema import (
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
from tests.console.discussion_wire_builder import session_wire
from tests.console.schedule_receipt_driver import (
    ClaimedOccurrence,
    claim_occurrence,
    no_upstream,
    pending_runs,
)
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.console_test_helpers import forge_failure_reply
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.scheduled_test_builder import (
    CALL_BUDGET_PATH,
    ScheduledTestBuilder,
    build_dag_action_json,
    call_budget_reply,
)

_SCHEDULES = "/diagnostics/console/schedules"


def test_manual_admission_replay_and_racing_executors_grant_only_once(tmp_path: Path) -> None:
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
        [pending] = pending_runs(builder=builder)
        assert pending.workspace_id is None

        occurrence_id = occurrence.occurrence_id
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(claim_occurrence, builder=builder, occurrence_id=occurrence_id)
                for _ in range(2)
            ]
            claims = [future.result() for future in futures]
        assert sum(claim.claimed for claim in claims) == 1
        assert sum(claim.claim_token is not None for claim in claims) == 1
        assert not claim_occurrence(builder=builder, occurrence_id=occurrence_id).claimed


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
        claimed = ClaimedOccurrence(
            builder=builder, occurrence_id=occurrence.occurrence_id, handler=no_upstream
        )

        def completed(execution_id: str) -> ScheduledOccurrenceItem | None:
            return claimed.report(report_status="completed", execution_id=execution_id, error=None)

        assert completed("invented-turn") is None
        unrelated = asyncio.run(
            builder.persist_receipt(thread_id="another-thread", error_code=None)
        )
        assert completed(unrelated) is None
        turn_id = asyncio.run(
            builder.persist_receipt(
                error_code=None,
            )
        )
        result = completed(turn_id)
        assert result is not None
        assert result.status == "completed" and result.execution_id == turn_id
        assert completed(turn_id) == result
        assert claimed.report(report_status="running", execution_id=turn_id, error=None) is None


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
        claimed = ClaimedOccurrence(
            builder=builder, occurrence_id=occurrence.occurrence_id, handler=no_upstream
        )
        uncertain_turn = asyncio.run(
            builder.persist_receipt(
                execution_status=ConsoleChatExecutionStatusEnum.FAILED,
                error_code=ConsoleChatErrorCodeEnum.CLI_TIMEOUT,
            )
        )
        reported = claimed.report(
            report_status="dispatch_unknown",
            execution_id=uncertain_turn,
            error="Reply was lost after sending",
        )
        assert reported is not None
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
        assert pending_runs(builder=builder) == []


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
        [pending] = pending_runs(builder=builder)
        assert (
            client.patch(f"{_SCHEDULES}/{schedule_id}", json={"enabled": False}).status_code
            == status.HTTP_200_OK
        )
        assert not claim_occurrence(
            builder=builder, occurrence_id=pending.occurrence.occurrence_id
        ).claimed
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
        assert len(pending_runs(builder=builder)) == 1


@pytest.mark.parametrize(
    ("terminal_source_status", "terminal_report_status"),
    [("completed", "completed"), ("partial", "failed")],
)
def test_discussion_reports_follow_real_source_lifecycle(
    tmp_path: Path, terminal_source_status: str, terminal_report_status: str
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    source = session_wire(session_id="scheduled-discussion-source")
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
        claimed = ClaimedOccurrence(
            builder=builder, occurrence_id=occurrence.occurrence_id, handler=handler
        )

        def report(report_status: str) -> ScheduledOccurrenceItem | None:
            return claimed.report(
                report_status=report_status, execution_id="scheduled-discussion-source", error=None
            )

        assert report("run_created") is not None
        assert report("completed") is None
        assert report("running") is not None
        source["status"] = terminal_source_status
        ended = report(terminal_report_status)
        assert ended is not None and ended.status == terminal_report_status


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
        assert len(pending_runs(builder=builder)) == 1


def test_dag_receipts_use_source_snapshot_and_do_not_confuse_active_with_running(
    tmp_path: Path,
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    workspace_id, location_id, run_id = str(uuid4()), str(uuid4()), str(uuid4())
    source_state = ["ACTIVE"]

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "GET"
            and request.url.path == f"/v1/workspaces/{workspace_id}/dag-runs/{run_id}"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        dag_run_id=run_id,
                        state=source_state[0],
                        created_at_ms=now_epoch_ms(),
                    ),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                },
            )
        return httpx.Response(
            status.HTTP_404_NOT_FOUND, json={"error": "unexpected upstream request"}
        )

    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["workspace_id"] = workspace_id
    payload["action"] = {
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
        invalid = client.post(_SCHEDULES, json=payload)
        assert invalid.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        # Schedules stored before the lease removal carry this key as null and must keep loading.
        action_request["authority"] = None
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
        claimed = ClaimedOccurrence(
            builder=builder, occurrence_id=occurrence.occurrence_id, handler=handler
        )

        def report(report_status: str) -> ScheduledOccurrenceItem | None:
            return claimed.report(report_status=report_status, execution_id=run_id, error=None)

        assert report("run_created") is not None
        assert report("running") is None
        assert report("completed") is None
        source_state[0] = "SETTLED"
        completed = report("completed")
        assert completed is not None and completed.status == "completed"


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
    terminal = {"completed", "failed", "blocked", "parked", "dispatch_unknown", "skipped"}
    while time.monotonic() < deadline:
        rows = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules
        if rows and rows[0].last_occurrence is not None:
            occ = rows[0].last_occurrence
            if str(occ.status) in terminal:
                return occ
        time.sleep(0.03)
    raise AssertionError("Timed out waiting for background schedule daemon to reach terminal state")


def _discussion_action() -> JsonObject:
    return {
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


def _assert_stored_summary_says_it_was_cut(*, builder: ScheduledTestBuilder, full: str) -> None:
    """Check the stored summary, not the preview in the schedule list."""

    async def read() -> str | None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                return await session.scalar(select(ScheduledOccurrenceORM.result_summary))
        finally:
            await database.dispose()

    stored = asyncio.run(read())
    assert stored is not None and len(stored) <= 32_768
    kept, _, mark = stored.rpartition("\n")
    assert full.startswith(kept)
    assert mark == f"[길이 한도로 잘림: 전체 {len(full)}자 중 앞 {len(kept)}자만 남김]"


def test_daemon_executes_scheduled_chat_without_desktop_client(tmp_path: Path) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)
    runner_calls: list[JsonObject] = []
    reply = "Executed directly by Gateway daemon " + "가" * 40_000

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs":
            body = json.loads(request.content.decode("utf-8"))
            runner_calls.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": body["run_id"],
                    "execution_status": "completed",
                    "reply": reply,
                    "latency_ms": 9,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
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
        assert reply in history.text
        _assert_stored_summary_says_it_was_cut(builder=builder, full=reply)


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_stops"),
    [
        ("ends_in_time", "completed", 0),
        ("one_read_fails", "completed", 0),
        ("resumed_after_status_said_ended", "completed", 0),
        ("overdue", "failed", 1),
        ("overdue_first_stop_fails", "failed", 2),
        ("completed_as_stop_arrives", "completed", 1),
        ("completed_but_stop_refused", "completed", 1),
    ],
)
def test_daemon_executes_scheduled_discussion_without_desktop_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status: str,
    expected_stops: int,
) -> None:
    """A Discussion reaches its true outcome despite failed reads and failed deadline stops."""
    # Longer than the 1 s poll interval, so that a retry on the next poll would be noticed.
    stop_retry_seconds = 2.0
    monkeypatch.setattr(console_schedule_reconciler_app, "_STOP_RETRY_SECONDS", stop_retry_seconds)
    overdue = expected_stops > 0
    ended_status = "partial" if expected_status == "failed" else "completed"
    builder = ScheduledTestBuilder(root=tmp_path)
    session_id = "disc-daemon-01"
    status_polls = [0]
    reads_while_running = [0]
    stops: list[float] = []

    conclusion = "Moderator conclusion " + "나" * 40_000
    conclusion_turn: JsonObject = {
        "turnSeq": 1,
        "role": "moderator",
        "model": "gpt-6.2-astra",
        "text": conclusion,
        "reasoningSummary": None,
        "jobId": "job-1",
        "roundIndex": 1,
        "stepLabel": None,
        "isSteering": False,
        "events": [],
        "latencyMs": 10,
        "createdAtMs": now_epoch_ms(),
    }

    def source_status() -> str:
        ended = len(stops) == expected_stops if overdue else status_polls[0] >= 2
        return ended_status if ended else "running"

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        if request.method == "POST" and request.url.path == f"/v1/discussions/{session_id}/stop":
            stops.append(time.monotonic())
            if len(stops) < expected_stops:
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"code": "DOWN"})
            if scenario == "completed_but_stop_refused":
                return httpx.Response(status.HTTP_409_CONFLICT, json={"code": "INVALID_STATE"})
            doc = session_wire(session_id=session_id)
            doc["status"] = ended_status
            return httpx.Response(status.HTTP_200_OK, json=doc)
        if request.method == "POST" and request.url.path == "/v1/discussions":
            doc = session_wire(session_id=session_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "General"
            doc["status"] = "running"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_201_CREATED, json=doc)
        if request.method == "GET" and request.url.path == f"/v1/discussions/{session_id}":
            doc = session_wire(session_id=session_id)
            doc["workspaceId"] = None
            doc["workspaceName"] = "General"
            doc["status"] = source_status()
            if scenario == "ends_in_time":
                doc["turns"] = [conclusion_turn]
            reads_while_running[0] += doc["status"] == "running"
            doc["createdAtMs"] = now_ms
            doc["updatedAtMs"] = now_ms
            return httpx.Response(status.HTTP_200_OK, json=doc)
        if request.method == "GET" and request.url.path == f"/v1/discussions/{session_id}/status":
            status_polls[0] += 1
            if scenario == "one_read_fails" and status_polls[0] == 1:
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"code": "DOWN"})
            resumed = scenario == "resumed_after_status_said_ended" and status_polls[0] == 1
            polled_status = "completed" if resumed else source_status()
            return httpx.Response(
                status.HTTP_200_OK,
                json={"sessionId": session_id, "revision": 1, "status": polled_status},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    payload["action"] = _discussion_action()
    if overdue:
        payload["max_tick_duration_seconds"] = 1
    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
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
        final = _wait_for_terminal_occurrence(client=client, timeout_seconds=10.0)
        assert str(final.status) == expected_status, final.error
        assert final.execution_id == session_id
        assert len(stops) == expected_stops
        # Two reads confirm the RUN_CREATED and RUNNING reports; one more checks a false end.
        # A report would add a read of its own, so the count also proves that none was made.
        false_ends = int(scenario == "resumed_after_status_said_ended")
        assert reads_while_running[0] == 2 + false_ends
        assert all(later - earlier >= stop_retry_seconds for earlier, later in pairwise(stops))
        if expected_status == "failed":
            assert final.error is not None and "max tick duration" in final.error
        if scenario == "ends_in_time":
            _assert_stored_summary_says_it_was_cut(builder=builder, full=conclusion)


def test_daemon_executes_readonly_and_write_dags_with_scope_checks_only(
    tmp_path: Path,
) -> None:
    workspace_id = str(uuid4())
    location_id = str(uuid4())
    run_id = str(uuid4())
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
    forge_ops: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        now_ms = now_epoch_ms()
        path = request.url.path
        if request.method == "POST" and path.startswith("/api/v1/commands/"):
            cmd = json.loads(request.content.decode("utf-8"))
            op = cmd["op"]
            forge_ops.append(op)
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
            if op == "workspace.inventory":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "location_id": location_id,
                            "location_revision": 1,
                            "entries": [
                                {
                                    "status": "registered",
                                    "locator": locator,
                                    "display_name": "repo",
                                    "workspace": {
                                        "workspace_id": workspace_id,
                                        "workspace_revision": 1,
                                        "location_id": location_id,
                                        "root_path_base64": "L3RtcC9yZXBv",
                                        "root_fingerprint": "b" * 32,
                                        "created_at_ms": now_ms - 10_000,
                                        "updated_at_ms": now_ms,
                                    },
                                }
                            ],
                        },
                    },
                )
        if request.method == "POST" and path == f"/v1/workspaces/{workspace_id}/dag-runs/launch":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            launch_bodies.append(body)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        dag_run_id=run_id,
                        title=str(body.get("title", "Scheduled DAG")),
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "members": [
                        member_payload(
                            dag_run_id=run_id,
                            workspace_id=workspace_id,
                            roster_name="coordinator",
                        )
                    ],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{workspace_id}/dag-runs/{run_id}":
            inspect_polls[0] += 1
            settled = inspect_polls[0] >= 3
            inspected_run = run_payload(
                workspace_id=workspace_id,
                dag_run_id=run_id,
                state="SETTLED" if settled else "ACTIVE",
                created_at_ms=now_ms,
            )
            assert isinstance(inspected_run, dict)
            inspected_run["totalTurnsUsed"] = 2 if settled else 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": inspected_run,
                    "members": [
                        member_payload(
                            dag_run_id=run_id,
                            workspace_id=workspace_id,
                            member_state="WAITING" if settled else "WORKING",
                            roster_name="coordinator",
                        )
                    ],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE" if settled else "RUNNING",
                    "terminalDisposition": "DELIVERED" if settled else None,
                },
            )
        if path.startswith("/internal/v1/agent-profiles") or "/dag-runs/" in path:
            disallowed_paths.append(f"{request.method} {path}")
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"unhandled {path}"})

    ro_dir = tmp_path / "ro"
    ro_dir.mkdir()
    ro_builder = ScheduledTestBuilder(root=ro_dir)
    dag_payload = ro_builder.request(due_ms=now_epoch_ms() + 86_400_000)
    dag_payload["workspace_id"] = workspace_id
    dag_payload["action"] = {
        "kind": "dag",
        "request": {
            "scope": scope_dict,
            "authority": None,
            "count": 1,
            "provider": "codex",
            "model_id": "gpt-6-astra",
            "effect": "high",
            "prompt": "Run unattended read-only DAG inspection",
            "approval_mode": "ask_for_approval",
            "agent_slots": [],
            "excluded_model_ids": [],
            "workspace_host_path": str(tmp_path),
            "staged_dag_waves": False,
            "autonomous_coordinator": True,
        },
    }
    with ro_builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        created = client.post(_SCHEDULES, json=dag_payload)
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

    inspect_polls[0] = 0
    rw_dir = tmp_path / "rw"
    rw_dir.mkdir()
    rw_builder = ScheduledTestBuilder(root=rw_dir)
    write_payload = dict(dag_payload)
    raw_action = dag_payload["action"]
    assert isinstance(raw_action, dict)
    write_action = dict(raw_action)
    raw_req = write_action["request"]
    assert isinstance(raw_req, dict)
    write_req = dict(raw_req)
    write_req["approval_mode"] = "approve_for_me"
    write_action["request"] = write_req
    write_payload["action"] = write_action
    with rw_builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        created_rw = client.post(_SCHEDULES, json=write_payload)
        assert created_rw.status_code == status.HTTP_200_OK, created_rw.text
        rw_sched_id = (
            SchedulesResponse.model_validate_json(created_rw.content).schedules[0].schedule_id
        )
        client.post(f"{_SCHEDULES}/{rw_sched_id}/run-now", json={"request_id": str(uuid4())})
        final_rw = _wait_for_terminal_occurrence(client=client)
        assert str(final_rw.status) == "completed", final_rw.error
        assert final_rw.execution_id == run_id

    assert launch_bodies[1]["approvalMode"] == "workspace-write"
    assert "forgeSessionId" not in launch_bodies[1]
    assert set(forge_ops) == {"location.list", "workspace.inventory"}


@pytest.mark.parametrize(
    (
        "case_id",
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
            True,
            True,
            "CANDIDATE_READY",
            "IDLE",
            "DELIVERED",
            "STAGED_DAG_WAVES",
            "completed",
        ),
        (
            "running_report_conflict",
            False,
            True,
            "CANDIDATE_READY",
            "IDLE",
            "DELIVERED",
            "AUTONOMOUS",
            "completed",
        ),
        (
            "manual_roster_aborted",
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
            True,
            "ACTIVE",
            "PAUSED",
            None,
            "AUTONOMOUS",
            "dispatch_unknown",
        ),
        (
            "active_idle_delivered_completed",
            False,
            True,
            "ACTIVE",
            "IDLE",
            "DELIVERED",
            "AUTONOMOUS",
            "completed",
        ),
        (
            "active_idle_hold_unresolved_not_completed",
            False,
            True,
            "ACTIVE",
            "IDLE",
            "HOLD_UNRESOLVED",
            "AUTONOMOUS",
            "parked",
        ),
        (
            "active_idle_needs_decision_not_completed",
            False,
            True,
            "ACTIVE",
            "IDLE",
            "NEEDS_USER_DECISION",
            "AUTONOMOUS",
            "parked",
        ),
    ],
)
def test_thin_scheduled_dag_executor_maps_styles_slots_and_terminal_states(
    tmp_path: Path,
    case_id: str,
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
    has_conflict = case_id == "running_report_conflict"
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
            if op == "workspace.inventory":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": True,
                        "result": {
                            "location_id": location_id,
                            "location_revision": 1,
                            "entries": [
                                {
                                    "status": "registered",
                                    "locator": locator,
                                    "display_name": "repo",
                                    "workspace": {
                                        "workspace_id": workspace_id,
                                        "workspace_revision": 1,
                                        "location_id": location_id,
                                        "root_path_base64": "L3RtcC9yZXBv",
                                        "root_fingerprint": "b" * 32,
                                        "created_at_ms": now_ms - 10_000,
                                        "updated_at_ms": now_ms,
                                    },
                                }
                            ],
                        },
                    },
                )
        if request.method == "POST" and path == f"/v1/workspaces/{workspace_id}/dag-runs/launch":
            body: JsonObject = json.loads(request.content.decode("utf-8"))
            captured_launches.append(body)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        dag_run_id=run_id,
                        state="ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "members": [],
                    "driverStatus": "RUNNING",
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{workspace_id}/dag-runs/{run_id}":
            inspect_calls[0] += 1
            # The second read verifies the RUNNING report; an idle run there answers it with 409.
            refuse_running = has_conflict and inspect_calls[0] == 2
            settled_phase = inspect_calls[0] >= (4 if has_conflict else 3)
            active_driver_status = "IDLE" if refuse_running else "RUNNING"
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": run_payload(
                        workspace_id=workspace_id,
                        dag_run_id=run_id,
                        state=terminal_run_state if settled_phase else "ACTIVE",
                        created_at_ms=now_ms,
                    ),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": (
                        terminal_driver_status if settled_phase else active_driver_status
                    ),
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
        "kind": "dag",
        "request": {
            "scope": scope_dict,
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
    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        sched_id = SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        client.post(f"{_SCHEDULES}/{sched_id}/run-now", json={"request_id": str(uuid4())})
        final = _wait_for_terminal_occurrence(client=client, timeout_seconds=10.0)
        assert str(final.status) == expected_occurrence_status, (case_id, final.error)
        assert final.execution_id == run_id

    # created, running, one active poll, one settled poll, completed: RUNNING is reported once.
    assert not has_conflict or inspect_calls[0] == 5
    assert len(captured_launches) == 1
    launched = captured_launches[0]
    assert "scopedSource" not in launched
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


def test_invalid_stored_action_is_blocked_without_hiding_other_pending_occurrences(
    tmp_path: Path,
) -> None:
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _corrupt(model: type[ScheduledOccurrenceORM | ScheduleORM], row_id: str) -> None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                row = await session.get(model, row_id)
                assert row is not None
                row.action_json = '{"kind": "removed"}'
                await session.commit()
        finally:
            await database.dispose()

    async def _stored_outcome(schedule_id: str) -> tuple[bool, str | None]:
        database = builder.database()
        try:
            async with database.create_session() as session:
                row = await session.get(ScheduleORM, schedule_id)
                assert row is not None
                return row.enabled, row.last_run_status
        finally:
            await database.dispose()

    due_ms = now_epoch_ms() + 86_400_000
    with builder.client() as client:
        for thread_id in ("broken", "healthy"):
            created = client.post(
                _SCHEDULES, json=builder.request(due_ms=due_ms, thread_id=thread_id)
            )
            assert created.status_code == status.HTTP_200_OK, created.text
        assert asyncio.run(builder.admit(now_ms=due_ms)) == 2
        runs = pending_runs(builder=builder)
        assert len(runs) == 2
        asyncio.run(_corrupt(ScheduledOccurrenceORM, runs[0].occurrence.occurrence_id))
        assert pending_runs(builder=builder) == runs[1:]
        schedules = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules
        statuses = {
            row.last_occurrence.occurrence_id: str(row.last_occurrence.status)
            for row in schedules
            if row.last_occurrence is not None
        }
        assert statuses == {
            runs[0].occurrence.occurrence_id: "blocked",
            runs[1].occurrence.occurrence_id: "waiting_executor",
        }
        errors = [row.last_occurrence.error for row in schedules if row.last_occurrence is not None]
        assert any(error is not None and "'kind'" in error for error in errors)

        known_ids = {row.schedule_id for row in schedules}
        created = client.post(
            _SCHEDULES, json=builder.request(due_ms=due_ms + 1, thread_id="misconfigured")
        )
        rows = SchedulesResponse.model_validate_json(created.content).schedules
        [schedule_id] = {row.schedule_id for row in rows} - known_ids
        asyncio.run(_corrupt(ScheduleORM, schedule_id))
        assert asyncio.run(builder.admit(now_ms=due_ms + 1)) == 0
        enabled, last_run_status = asyncio.run(_stored_outcome(schedule_id))
        assert not enabled
        assert last_run_status is not None and "'kind'" in last_run_status


def test_invalid_stored_schedule_is_omitted_without_breaking_the_schedule_list(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One stored row with a retired lease must not block listing, creating or its own deletion."""
    builder = ScheduledTestBuilder(root=tmp_path)
    due_ms = now_epoch_ms() + 86_400_000
    stored_action: JsonObject = json.loads(
        build_dag_action_json(workspace_id=str(uuid4()), workspace_host_path=str(tmp_path))
    )
    dag_request = stored_action["request"]
    assert isinstance(dag_request, dict)
    dag_request["authority"] = {"writer_lease_id": str(uuid4())}
    retired_action = json.dumps(stored_action)

    async def _swap_stored_action(schedule_id: str, action_json: str) -> str | None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                row = await session.get(ScheduleORM, schedule_id)
                assert row is not None
                previous = row.action_json
                row.action_json = action_json
                await session.commit()
                return previous
        finally:
            await database.dispose()

    def _listed_ids(response: httpx.Response) -> set[str]:
        assert response.status_code == status.HTTP_200_OK, response.text
        rows = SchedulesResponse.model_validate_json(response.content).schedules
        return {row.schedule_id for row in rows}

    with builder.client() as client:
        [invalid_id] = _listed_ids(
            client.post(_SCHEDULES, json=builder.request(due_ms=due_ms, thread_id="invalid"))
        )
        both = _listed_ids(
            client.post(_SCHEDULES, json=builder.request(due_ms=due_ms, thread_id="valid"))
        )
        asyncio.run(_swap_stored_action(invalid_id, retired_action))

        caplog.clear()
        assert _listed_ids(client.get(_SCHEDULES)) == both - {invalid_id}
        [warning] = [m for m in caplog.messages if m.startswith("Omitting invalid schedule")]
        assert invalid_id in warning and "authority" in warning

        created = _listed_ids(
            client.post(_SCHEDULES, json=builder.request(due_ms=due_ms, thread_id="new"))
        )
        assert invalid_id not in created and len(created) == 2
        assert asyncio.run(_swap_stored_action(invalid_id, retired_action)) == retired_action
        assert _listed_ids(client.delete(f"{_SCHEDULES}/{invalid_id}")) == created

    async def _is_stored() -> bool:
        database = builder.database()
        try:
            async with database.create_session() as session:
                return await session.get(ScheduleORM, invalid_id) is not None
        finally:
            await database.dispose()

    assert not asyncio.run(_is_stored())


@pytest.mark.parametrize(
    ("find_failure", "expected_error"),
    [
        (None, "Upstream forge"),
        ((409, "WORKSPACE_NOT_REGISTERED"), "stale_scope: "),
        ((409, "FORGE_UNAVAILABLE"), "blocked_forge: FORGE_UNAVAILABLE by Forge"),
    ],
)
def test_forge_refusal_before_dag_launch_blocks_without_skipping_the_next_tick(
    tmp_path: Path,
    find_failure: tuple[int, str] | None,
    expected_error: str,
) -> None:
    """Forge down, or a stale scope Forge cannot renew, launches nothing and keeps ticking."""
    workspace_id = str(uuid4())
    launches: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/v1/commands/"):
            if find_failure is None:
                raise httpx.ConnectError("Forge is restarting", request=request)
            request_id = json.loads(request.content)["request_id"]
            if request.url.path.endswith("/workspace.find"):
                return forge_failure_reply(failure=find_failure, request_id=request_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {"entries": []},
                },
            )
        if request.url.path.endswith("/dag-runs/launch"):
            launches.append(request.url.path)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unhandled"})

    builder = ScheduledTestBuilder(root=tmp_path)
    action: JsonObject = json.loads(
        build_dag_action_json(workspace_id=workspace_id, workspace_host_path=str(tmp_path))
    )
    dag_request = action["request"]
    assert isinstance(dag_request, dict)
    dag_request["approval_mode"] = "approve_for_me"
    payload = builder.request(due_ms=now_epoch_ms())
    payload["workspace_id"] = workspace_id
    payload["trigger"] = {"kind": "cron", "cron_expression": "0 0 1 1 *", "timezone": "UTC"}
    payload["action"] = action
    with builder.daemon_client(handler=handler, runner_config_handler=None) as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule = SchedulesResponse.model_validate_json(created.content).schedules[0]
        client.post(
            f"{_SCHEDULES}/{schedule.schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        first = _wait_for_terminal_occurrence(client=client)
        assert str(first.status) == "blocked", first.error
        assert first.error is not None and first.error.startswith(expected_error), first.error
        assert schedule.next_run_at_ms is not None
        assert asyncio.run(builder.admit(now_ms=schedule.next_run_at_ms)) == 1
        after = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules[0]
        assert after.last_occurrence is not None
        assert after.last_occurrence.occurrence_id != first.occurrence_id
        assert str(after.last_occurrence.status) != "skipped"
    assert launches == []


@pytest.mark.parametrize(
    ("kind", "is_reachable", "expected_error"),
    [
        ("chat", True, "blocked_call_budget: 9/9 AI calls in the last 24 hours"),
        ("discussion", True, "blocked_call_budget: 9/9 AI calls in the last 24 hours"),
        ("dag", True, "blocked_call_budget: 9/9 AI calls in the last 24 hours"),
        ("chat", False, "AI call budget could not be checked: Orchestration is starting"),
    ],
)
def test_no_tick_starts_without_call_budget(
    tmp_path: Path, kind: str, is_reachable: bool, expected_error: str
) -> None:
    """A spent or unreadable budget blocks each kind before any effect, not as a failure."""
    other_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != CALL_BUDGET_PATH:
            other_calls.append(f"{request.method} {request.url.path}")
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unhandled"})
        if is_reachable:
            return call_budget_reply(used=9, limit=9)
        return httpx.Response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            json={"code": "STARTING", "message": "Orchestration is starting"},
        )

    builder = ScheduledTestBuilder(root=tmp_path)
    payload = builder.request(due_ms=now_epoch_ms() + 86_400_000)
    if kind == "discussion":
        payload["action"] = _discussion_action()
    if kind == "dag":
        workspace_id = str(uuid4())
        payload["workspace_id"] = workspace_id
        payload["action"] = json.loads(
            build_dag_action_json(workspace_id=workspace_id, workspace_host_path=str(tmp_path))
        )
    with builder.daemon_client_without_call_budget(
        handler=handler, runner_config_handler=None
    ) as client:
        created = client.post(_SCHEDULES, json=payload)
        assert created.status_code == status.HTTP_200_OK, created.text
        schedule = SchedulesResponse.model_validate_json(created.content).schedules[0]
        other_calls.clear()
        client.post(
            f"{_SCHEDULES}/{schedule.schedule_id}/run-now", json={"request_id": str(uuid4())}
        )
        final = _wait_for_terminal_occurrence(client=client)
        assert (str(final.status), final.error) == ("blocked", expected_error)
        assert final.execution_id is None
        after = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content).schedules[0]
        assert after.liveness.consecutive_failures == 0
        assert after.liveness.circuit_open_at_ms is None
    assert other_calls == []


def test_call_budget_question_names_earlier_work_and_leaves_out_what_never_ran(
    tmp_path: Path,
) -> None:
    """A blocked chat must not count, or the schedule could never leave its limit."""
    builder = ScheduledTestBuilder(root=tmp_path)
    questions: list[JsonObject] = []
    runs: list[str] = []
    discussion_id, dag_run_id, chat_started_ms = "disc-earlier", str(uuid4()), now_epoch_ms() - 1

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == CALL_BUDGET_PATH:
            questions.append(json.loads(request.content))
            return call_budget_reply(used=2 if len(questions) == 1 else 1, limit=2)
        if request.url.path == "/v1/runs":
            run_id = json.loads(request.content)["run_id"]
            runs.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": run_id,
                    "execution_status": "completed",
                    "reply": "done",
                    "latency_ms": 1,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unhandled"})

    async def seed(schedule_id: str) -> None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                for owner, kind, execution_id, started_at_ms in (
                    (schedule_id, "discussion", discussion_id, 1),
                    (schedule_id, "discussion", None, 1),
                    (schedule_id, "dag", dag_run_id, 1),
                    (schedule_id, "chat", "turn-earlier", chat_started_ms),
                    (schedule_id, "chat", None, None),
                    ("another-schedule", "chat", "turn-other", 1),
                ):
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=str(uuid4()),
                            schedule_id=owner,
                            trigger_key=str(uuid4()),
                            action_json="{}",
                            workspace_id=None,
                            workspace_name="General",
                            prompt_text="earlier",
                            skill_ids_json=[],
                            execution_kind=kind,
                            status="completed",
                            due_at_ms=1,
                            created_at_ms=1,
                            updated_at_ms=1,
                            revision=1,
                            executor_id=None,
                            claim_token=None,
                            dispatch_started_at_ms=started_at_ms,
                            execution_id=execution_id,
                            error=None,
                            result_summary=None,
                            safe_mode_tick=False,
                        )
                    )
                await session.commit()
        finally:
            await database.dispose()

    with builder.daemon_client_without_call_budget(
        handler=handler, runner_config_handler=None
    ) as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        schedule = SchedulesResponse.model_validate_json(created.content).schedules[0]
        asyncio.run(seed(schedule.schedule_id))
        outcomes: list[str] = []
        for _ in range(2):
            client.post(
                f"{_SCHEDULES}/{schedule.schedule_id}/run-now", json={"request_id": str(uuid4())}
            )
            outcomes.append(str(_wait_for_terminal_occurrence(client=client).status))
    assert outcomes == ["blocked", "completed"]
    assert len(runs) == 1
    expected: JsonObject = {
        "discussionSessionIds": [discussion_id],
        "dagRunIds": [dag_run_id],
        "chatStartedAtMs": [chat_started_ms],
    }
    assert questions == [expected, expected]


def test_once_schedule_runs_again_after_a_call_budget_block(tmp_path: Path) -> None:
    """Admission uses up the only run, so each budget block gives it back; run-now does not."""
    builder = ScheduledTestBuilder(root=tmp_path)
    answers = ["unreadable", "spent", "allowed", "spent"]
    asked: list[str] = []
    runs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == CALL_BUDGET_PATH:
            answer = answers[len(asked)]
            asked.append(answer)
            if answer == "unreadable":
                return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"code": "DOWN"})
            return call_budget_reply(used=2 if answer == "spent" else 1, limit=2)
        if request.url.path == "/v1/runs":
            runs.append(json.loads(request.content)["run_id"])
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": runs[-1],
                    "execution_status": "completed",
                    "reply": "done",
                    "latency_ms": 1,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unhandled"})

    async def make_due(schedule_id: str) -> None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                row = await session.get(ScheduleORM, schedule_id)
                assert row is not None
                row.next_run_at_ms = now_epoch_ms()
                await session.commit()
        finally:
            await database.dispose()

    with builder.daemon_client_without_call_budget(
        handler=handler, runner_config_handler=None
    ) as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=now_epoch_ms() + 86_400_000))
        schedule_id = (
            SchedulesResponse.model_validate_json(created.content).schedules[0].schedule_id
        )

        def outcome(*, question: int) -> tuple[str, int | None]:
            deadline = time.monotonic() + 10.0
            while len(asked) < question and time.monotonic() < deadline:
                time.sleep(0.03)
            assert len(asked) == question
            occurrence = _wait_for_terminal_occurrence(client=client)
            listed = SchedulesResponse.model_validate_json(client.get(_SCHEDULES).content)
            return str(occurrence.status), listed.schedules[0].next_run_at_ms

        for question in (1, 2):
            asyncio.run(make_due(schedule_id))
            state, next_run_at_ms = outcome(question=question)
            assert state == "blocked"
            assert next_run_at_ms is not None and next_run_at_ms > now_epoch_ms() + 60_000
        asyncio.run(make_due(schedule_id))
        assert outcome(question=3) == ("completed", None)
        client.post(f"{_SCHEDULES}/{schedule_id}/run-now", json={"request_id": str(uuid4())})
        assert outcome(question=4) == ("blocked", None)
    assert len(runs) == 1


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
