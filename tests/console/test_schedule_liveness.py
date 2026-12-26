"""Contract tests for schedule liveness, PARKED non-blocking policy, circuit breaker, and dead-man switch."""

from __future__ import annotations

import asyncio
import json
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException, status
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import app.console.application.hub.console_schedule_receipt_app as schedule_receipt_app
from app.console.application.hub import console_project_lock_registry, console_schedule_runner
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_receipt_app import report_schedule_occurrence
from app.console.application.hub.console_scheduled_run_app import admit_due_schedule_occurrences
from app.console.application.hub.schedule.console_schedule_approval_app import (
    resolve_schedule_occurrence_entry,
)
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    report_occurrence_transition,
)
from app.console.application.hub.schedule.console_schedule_dag_launch_app import (
    _maybe_hold_ephemeral_write_lock,
)
from app.console.application.hub.schedule.console_schedule_dag_monitor_app import (
    monitor_scheduled_dag_until_terminal,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.application.hub.schedule.console_schedule_reconciler_app import (
    OccurrenceTaskTracker,
    reattach_orphaned_running_schedule_occurrences,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    is_provider_unavailable_error,
    scan_deadman_switches,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    OrganizationCeoMessageORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.schema.hub.console_schedule_schema import (
    ReportScheduleOccurrenceRequest,
    ResolveScheduleOccurrenceRequest,
    ScheduledAction,
    SchedulesResponse,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.dag_run.dag_run_run_parsers import (
    parse_dag_run_inspection,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunInspectionResponseDict,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CeoChatMessageRoleEnum,
    ScheduleApprovalStateEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceResolutionEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleOnParkedPolicyEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import SettlementQualityEnum
from app.shared.types.base_types import JsonObject
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.gateway_test_builder import GatewaySettingsBuilder
from tests.shared.postgres_test_schema import ensure_test_schema
from tests.shared.scheduled_test_builder import (
    ScheduledTestBuilder,
    build_dag_action_json,
    create_cron_chat_schedule,
)

_SCHEDULES = "/diagnostics/console/schedules"
_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_DAG_RUN_ID = "00000000-0000-0000-0000-000000000002"
_BASE_NOW_MS = 1_767_225_600_000


def test_provider_outage_detection_ignores_status_code_shaped_run_ids() -> None:
    """A numeric run identifier containing 503 must count as an ordinary failure."""
    assert is_provider_unavailable_error(error="executor run-503-17 failed") is False
    assert is_provider_unavailable_error(error="executor failed: HTTP 503") is True


def test_parked_admission_policies_and_safe_mode_prompt_guard(tmp_path: Path) -> None:
    """Verify SKIP, CONTINUE, and SAFE_MODE_TICK behavior when a prior occurrence is PARKED."""
    builder = ScheduledTestBuilder(root=tmp_path)
    with builder.client() as client:
        skip_id = create_cron_chat_schedule(
            client=client,
            builder=builder,
            on_parked=ScheduleOnParkedPolicyEnum.SKIP,
            base_now_ms=_BASE_NOW_MS,
            schedules_path=_SCHEDULES,
        )
        cont_id = create_cron_chat_schedule(
            client=client,
            builder=builder,
            on_parked=ScheduleOnParkedPolicyEnum.CONTINUE,
            base_now_ms=_BASE_NOW_MS,
            schedules_path=_SCHEDULES,
        )
        safe_id = create_cron_chat_schedule(
            client=client,
            builder=builder,
            on_parked=ScheduleOnParkedPolicyEnum.SAFE_MODE_TICK,
            base_now_ms=_BASE_NOW_MS,
            schedules_path=_SCHEDULES,
        )

    async def _seed_and_admit() -> tuple[str, str, ScheduledOccurrenceORM, ScheduledOccurrenceORM]:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        try:
            async with database.create_session() as session:
                for idx, sid in enumerate((skip_id, cont_id, safe_id)):
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=f"occ-parked-{idx}",
                            schedule_id=sid,
                            trigger_key=f"due:initial-{idx}",
                            action_json=json.dumps(
                                TypeAdapter(dict[str, JsonValue]).validate_python(
                                    builder.request(due_ms=_BASE_NOW_MS)["action"]
                                )
                            ),
                            workspace_id=None,
                            workspace_name="General",
                            prompt_text="Inspect",
                            skill_ids_json=[],
                            execution_kind=ScheduleExecutionKindEnum.CHAT.value,
                            status=ScheduleOccurrenceStatusEnum.PARKED.value,
                            due_at_ms=_BASE_NOW_MS,
                            created_at_ms=_BASE_NOW_MS,
                            updated_at_ms=_BASE_NOW_MS,
                            revision=1,
                            executor_id=None,
                            claim_token=None,
                            dispatch_started_at_ms=None,
                            execution_id="exec-parked",
                            error="Escalated",
                            result_summary=None,
                            safe_mode_tick=False,
                        )
                    )
                await session.execute(
                    update(ScheduleORM).values(next_run_at_ms=_BASE_NOW_MS + 300_000)
                )
                await session.commit()
                admitted = await admit_due_schedule_occurrences(
                    session=session,
                    now_ms=_BASE_NOW_MS + 300_000,
                    limit=16,
                )
                assert admitted == 3
                rows = list(
                    await session.scalars(
                        select(ScheduledOccurrenceORM).where(
                            ScheduledOccurrenceORM.due_at_ms == _BASE_NOW_MS + 300_000
                        )
                    )
                )
                by_schedule = {row.schedule_id: row for row in rows}
                return (
                    by_schedule[skip_id].status,
                    by_schedule[cont_id].status,
                    by_schedule[cont_id],
                    by_schedule[safe_id],
                )
        finally:
            await database.dispose()

    skip_status, cont_status, cont_occ, safe_occ = asyncio.run(_seed_and_admit())
    assert skip_status == ScheduleOccurrenceStatusEnum.SKIPPED.value
    assert cont_status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
    assert cont_occ.safe_mode_tick is False
    assert safe_occ.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
    assert safe_occ.safe_mode_tick is True


def test_circuit_breaker_failure_degraded_and_provider_exemption(tmp_path: Path) -> None:
    """Verify 3-strike circuit breaker across FAILED, DEGRADED_PARTIAL_ROSTER, and provider outage."""
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()

        run_state = "SETTLED"

        def _handler(request: httpx.Request) -> httpx.Response:
            payload: JsonObject = {
                "run": run_payload(
                    workspace_id=_WORKSPACE_ID,
                    dag_run_id=_DAG_RUN_ID,
                    state=run_state,
                    created_at_ms=_BASE_NOW_MS + 1_000,
                ),
                "members": [member_payload(workspace_id=_WORKSPACE_ID, dag_run_id=_DAG_RUN_ID)],
                "verdicts": [],
                "acceptanceCriteria": [],
                "driverStatus": "IDLE",
                "terminalDisposition": "DELIVERED" if run_state != "ABORTED" else None,
            }
            return httpx.Response(status.HTTP_200_OK, json=payload)

        try:
            async with (
                httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client,
                database.create_session() as session,
            ):
                calling = OrchestrationCalling(
                    client=http_client,
                    base_url="https://orchestration.test",
                    authorization=None,
                    trace=None,
                    session_id=None,
                )
                schedule_id = "sched-cb-1"
                session.add(
                    ScheduleORM(
                        schedule_id=schedule_id,
                        title="Circuit Breaker Test",
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="Quant",
                        prompt_text="Check",
                        cron_expression="*/5 * * * *",
                        frequency_label="Every 5m",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=None,
                        last_run_status=None,
                        created_at_ms=_BASE_NOW_MS,
                        updated_at_ms=_BASE_NOW_MS,
                        team_id=None,
                        team_name=None,
                        organization_id=None,
                        organizer_profile_id=None,
                        organizer_name=None,
                        organizer_role=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        escalation_reason=None,
                        inject_prior_summary=False,
                        trigger_json=json.dumps(
                            {"kind": "cron", "cron_expression": "*/5 * * * *", "timezone": "UTC"}
                        ),
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=_BASE_NOW_MS + 300_000,
                        admission_revision=1,
                        max_consecutive_failures=3,
                    )
                )
                await session.commit()

                async def _report_dag(
                    *,
                    occ_id: str,
                    due_ms: int,
                    target: ScheduleReportStatusEnum,
                    err: str | None,
                    quality: SettlementQualityEnum | None,
                ) -> None:
                    token = str(uuid4())
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=occ_id,
                            schedule_id=schedule_id,
                            trigger_key=f"due:{due_ms}",
                            action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                            workspace_id=_WORKSPACE_ID,
                            workspace_name="Quant",
                            prompt_text="Check",
                            skill_ids_json=[],
                            execution_kind=ScheduleExecutionKindEnum.DAG.value,
                            status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                            due_at_ms=due_ms,
                            created_at_ms=due_ms,
                            updated_at_ms=due_ms,
                            revision=1,
                            executor_id=str(uuid4()),
                            claim_token=token,
                            dispatch_started_at_ms=50,
                            execution_id=_DAG_RUN_ID,
                            error=None,
                            result_summary=None,
                            safe_mode_tick=False,
                        )
                    )
                    await session.commit()
                    await report_schedule_occurrence(
                        session=session,
                        occurrence_id=occ_id,
                        payload=ReportScheduleOccurrenceRequest(
                            claim_token=UUID(token),
                            status=target,
                            execution_id=_DAG_RUN_ID,
                            error=err,
                            result_summary="ok"
                            if target == ScheduleReportStatusEnum.COMPLETED
                            else None,
                            settlement_quality=quality,
                        ),
                        now_ms=due_ms + 100,
                        orchestration_calling=calling,
                    )

                run_state = "ABORTED"
                await _report_dag(
                    occ_id="occ-prov",
                    due_ms=_BASE_NOW_MS + 1,
                    target=ScheduleReportStatusEnum.FAILED,
                    err="HTTP 503 provider unavailable",
                    quality=None,
                )
                sched = await session.get(ScheduleORM, schedule_id)
                assert sched is not None
                assert sched.consecutive_failures == 0
                assert sched.circuit_open_at_ms is None

                run_state = "SETTLED"
                for idx in range(3):
                    await _report_dag(
                        occ_id=f"occ-deg-{idx}",
                        due_ms=_BASE_NOW_MS + 10 + idx,
                        target=ScheduleReportStatusEnum.COMPLETED,
                        err=None,
                        quality=SettlementQualityEnum.DEGRADED_PARTIAL_ROSTER,
                    )
                sched = await session.get(ScheduleORM, schedule_id, populate_existing=True)
                assert sched is not None
                assert sched.consecutive_degraded_count == 3
                assert sched.circuit_open_at_ms is not None

                admitted = await admit_due_schedule_occurrences(
                    session=session,
                    now_ms=_BASE_NOW_MS + 300_000,
                    limit=16,
                )
                assert admitted == 1
                skipped_row = await session.scalar(
                    select(ScheduledOccurrenceORM).where(
                        ScheduledOccurrenceORM.due_at_ms == _BASE_NOW_MS + 300_000
                    )
                )
                assert skipped_row is not None
                assert skipped_row.status == ScheduleOccurrenceStatusEnum.SKIPPED.value
                assert skipped_row.error is not None and "circuit breaker" in skipped_row.error

                # Re-close circuit and test 3 consecutive hard FAILEDs after healthy reset
                sched.circuit_open_at_ms = None
                await session.commit()
                await _report_dag(
                    occ_id="occ-healthy",
                    due_ms=_BASE_NOW_MS + 20,
                    target=ScheduleReportStatusEnum.COMPLETED,
                    err=None,
                    quality=SettlementQualityEnum.FULL,
                )
                sched = await session.get(ScheduleORM, schedule_id, populate_existing=True)
                assert sched is not None
                assert sched.consecutive_degraded_count == 0
                assert sched.consecutive_failures == 0

                run_state = "ABORTED"
                for idx in range(3):
                    await _report_dag(
                        occ_id=f"occ-fail-{idx}",
                        due_ms=_BASE_NOW_MS + 30 + idx,
                        target=ScheduleReportStatusEnum.FAILED,
                        err="DAG run aborted",
                        quality=None,
                    )
                sched = await session.get(ScheduleORM, schedule_id, populate_existing=True)
                assert sched is not None
                assert sched.consecutive_failures == 3
                assert sched.circuit_open_at_ms is not None
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_resolve_parked_occurrence_resets_circuit_and_counters(tmp_path: Path) -> None:
    """Verify resolve_schedule_occurrence_entry accepts PARKED and clears open circuit breaker."""
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        try:
            async with database.create_session() as session:
                session.add(
                    ScheduleORM(
                        schedule_id="sched-park-res",
                        title="Resolve Parked",
                        workspace_id=None,
                        workspace_name="General",
                        prompt_text="Check",
                        cron_expression="*/5 * * * *",
                        frequency_label="Every 5m",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=_BASE_NOW_MS,
                        last_run_status=ScheduleOccurrenceStatusEnum.PARKED.value,
                        created_at_ms=_BASE_NOW_MS - 10_000,
                        updated_at_ms=_BASE_NOW_MS,
                        team_id=None,
                        team_name=None,
                        organization_id=None,
                        organizer_profile_id=None,
                        organizer_name=None,
                        organizer_role=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        escalation_reason=None,
                        inject_prior_summary=False,
                        trigger_json=json.dumps(
                            {"kind": "cron", "cron_expression": "*/5 * * * *", "timezone": "UTC"}
                        ),
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=_BASE_NOW_MS + 300_000,
                        admission_revision=1,
                        consecutive_failures=3,
                        consecutive_degraded_count=2,
                        max_consecutive_failures=3,
                        circuit_open_at_ms=_BASE_NOW_MS,
                        deadman_alerted_at_ms=_BASE_NOW_MS,
                    )
                )
                session.add(
                    ScheduledOccurrenceORM(
                        occurrence_id="occ-park-res",
                        schedule_id="sched-park-res",
                        trigger_key="due:1",
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        workspace_id=None,
                        workspace_name="General",
                        prompt_text="Check",
                        skill_ids_json=[],
                        execution_kind=ScheduleExecutionKindEnum.DAG.value,
                        status=ScheduleOccurrenceStatusEnum.PARKED.value,
                        due_at_ms=_BASE_NOW_MS,
                        created_at_ms=_BASE_NOW_MS,
                        updated_at_ms=_BASE_NOW_MS,
                        revision=1,
                        executor_id=None,
                        claim_token=None,
                        dispatch_started_at_ms=None,
                        execution_id=_DAG_RUN_ID,
                        error="Waiting owner",
                        result_summary=None,
                    )
                )
                await session.commit()

                resp = await resolve_schedule_occurrence_entry(
                    session=session,
                    occurrence_id="occ-park-res",
                    payload=ResolveScheduleOccurrenceRequest(
                        resolution=ScheduleOccurrenceResolutionEnum.MARK_COMPLETED,
                        note="Approved manually",
                    ),
                )
                assert len(resp.schedules) == 1
                sched_item = resp.schedules[0]
                assert sched_item.liveness is not None
                assert sched_item.liveness.circuit_open_at_ms is None
                assert sched_item.liveness.consecutive_failures == 0
                assert sched_item.liveness.consecutive_degraded_count == 0
                assert sched_item.liveness.last_healthy_at_ms is not None
                assert sched_item.liveness.deadman_alerted_at_ms is None
                assert sched_item.last_occurrence is not None
                assert sched_item.last_occurrence.status == ScheduleOccurrenceStatusEnum.COMPLETED
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_deadman_switch_alerts_once_per_anchor_and_resets_on_completion(tmp_path: Path) -> None:
    """Verify dead-man switch notifies Organization CEO room once per anchor and re-arms after completion."""
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        try:
            async with database.create_session() as session:
                session.add(
                    ScheduleORM(
                        schedule_id="sched-dm-1",
                        title="Quant Watch",
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="Quant",
                        prompt_text="Watch",
                        cron_expression="*/5 * * * *",
                        frequency_label="Every 5m",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=None,
                        last_run_status="parked",
                        created_at_ms=_BASE_NOW_MS,
                        updated_at_ms=_BASE_NOW_MS,
                        team_id="team-1",
                        team_name="Alpha",
                        organization_id="org-dm-1",
                        organizer_profile_id=None,
                        organizer_name=None,
                        organizer_role=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        escalation_reason=None,
                        inject_prior_summary=False,
                        trigger_json=json.dumps(
                            {"kind": "cron", "cron_expression": "*/5 * * * *", "timezone": "UTC"}
                        ),
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=_BASE_NOW_MS + 300_000,
                        admission_revision=1,
                        last_healthy_at_ms=_BASE_NOW_MS,
                    )
                )
                await session.commit()

            # Under 2 * 300s (= 600s): zero alerts
            assert (
                await scan_deadman_switches(database=database, now_ms=_BASE_NOW_MS + 599_000) == 0
            )
            # At 600s: fires once
            assert (
                await scan_deadman_switches(database=database, now_ms=_BASE_NOW_MS + 600_000) == 1
            )
            # Repeat scan without healthy completion: suppressed
            assert (
                await scan_deadman_switches(database=database, now_ms=_BASE_NOW_MS + 900_000) == 0
            )

            async with database.create_session() as session:
                msgs = list(
                    await session.scalars(
                        select(OrganizationCeoMessageORM).where(
                            OrganizationCeoMessageORM.organization_id == "org-dm-1"
                        )
                    )
                )
                assert len(msgs) == 1
                assert msgs[0].role == CeoChatMessageRoleEnum.ASSISTANT.value
                assert "[DEADMAN_SWITCH]" in msgs[0].content

                sched = await session.get(ScheduleORM, "sched-dm-1")
                assert sched is not None
                sched.last_healthy_at_ms = _BASE_NOW_MS + 1_000_000
                sched.deadman_alerted_at_ms = None
                await session.commit()

            # New healthy anchor + 600s -> alerts again
            assert (
                await scan_deadman_switches(database=database, now_ms=_BASE_NOW_MS + 1_600_000) == 1
            )
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_internal_schedule_completion_converges_after_overlapping_source_readback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A same-source completion committed during readback settles both internal reporters."""
    builder = ScheduledTestBuilder(root=tmp_path)
    due_at_ms = now_epoch_ms() + 60_000
    dispatch_started_at_ms = _BASE_NOW_MS + 2_000
    with builder.client() as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=due_at_ms))
        assert created.status_code == status.HTTP_200_OK, created.text
        schedules = SchedulesResponse.model_validate_json(created.content).schedules
        assert len(schedules) == 1
        schedule_id = schedules[0].schedule_id

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        occurrence_id = "occ-readback-race"
        claim_id = str(uuid4())
        readback_started = asyncio.Event()
        release_readback = asyncio.Event()
        verification_count = 0
        calling_client = httpx.AsyncClient()
        calling = OrchestrationCalling(
            client=calling_client,
            base_url="https://orchestration.test",
            authorization=None,
            trace=None,
            session_id=None,
        )

        async def _verify_source_execution(
            *,
            session: AsyncSession,
            row: ScheduledOccurrenceORM,
            action: ScheduledAction,
            execution_id: str | None,
            requested_status: str,
            orchestration_calling: OrchestrationCalling,
        ) -> None:
            nonlocal verification_count
            del session, action, orchestration_calling
            verification_count += 1
            assert execution_id == _DAG_RUN_ID
            assert requested_status == ScheduleReportStatusEnum.COMPLETED.value
            assert row.due_at_ms == due_at_ms
            assert row.dispatch_started_at_ms == dispatch_started_at_ms
            if verification_count == 1:
                readback_started.set()
                await release_readback.wait()

        monkeypatch.setattr(
            schedule_receipt_app,
            "_verify_source_execution",
            _verify_source_execution,
        )
        try:
            async with database.create_session() as session:
                session.add(
                    ScheduledOccurrenceORM(
                        occurrence_id=occurrence_id,
                        schedule_id=schedule_id,
                        trigger_key="due:readback-race",
                        action_json=json.dumps(builder.request(due_ms=due_at_ms)["action"]),
                        workspace_id=None,
                        workspace_name="General",
                        prompt_text="Inspect the scheduled task",
                        skill_ids_json=[],
                        execution_kind=ScheduleExecutionKindEnum.CHAT.value,
                        status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                        due_at_ms=due_at_ms,
                        created_at_ms=due_at_ms,
                        updated_at_ms=due_at_ms,
                        revision=1,
                        executor_id=str(uuid4()),
                        claim_token=claim_id,
                        dispatch_started_at_ms=dispatch_started_at_ms,
                        execution_id=_DAG_RUN_ID,
                        error=None,
                        result_summary=None,
                        safe_mode_tick=False,
                    )
                )
                await session.commit()

            async def _report_completion() -> None:
                await report_occurrence_transition(
                    database=database,
                    orchestration_calling=calling,
                    occurrence_id=occurrence_id,
                    claim_token=claim_id,
                    report_status=ScheduleReportStatusEnum.COMPLETED,
                    execution_id=_DAG_RUN_ID,
                    error=None,
                    result_summary="The run settled",
                    settlement_quality=None,
                )

            reconciler_report = asyncio.create_task(_report_completion())
            await asyncio.wait_for(readback_started.wait(), timeout=2.0)
            try:
                await _report_completion()
            finally:
                release_readback.set()
            await asyncio.wait_for(reconciler_report, timeout=2.0)

            with pytest.raises(HTTPException) as conflicting_report:
                await report_occurrence_transition(
                    database=database,
                    orchestration_calling=calling,
                    occurrence_id=occurrence_id,
                    claim_token=claim_id,
                    report_status=ScheduleReportStatusEnum.FAILED,
                    execution_id=_DAG_RUN_ID,
                    error="DAG run aborted",
                    result_summary=None,
                    settlement_quality=None,
                )
            assert conflicting_report.value.status_code == status.HTTP_409_CONFLICT

            with pytest.raises(HTTPException) as stale_claim:
                await report_occurrence_transition(
                    database=database,
                    orchestration_calling=calling,
                    occurrence_id=occurrence_id,
                    claim_token=str(uuid4()),
                    report_status=ScheduleReportStatusEnum.COMPLETED,
                    execution_id=_DAG_RUN_ID,
                    error=None,
                    result_summary="The run settled",
                    settlement_quality=None,
                )
            assert stale_claim.value.status_code == status.HTTP_403_FORBIDDEN

            async with database.create_session() as session:
                occurrence = await session.get(ScheduledOccurrenceORM, occurrence_id)
            assert occurrence is not None
            assert occurrence.status == ScheduleOccurrenceStatusEnum.COMPLETED.value
            assert occurrence.execution_id == _DAG_RUN_ID
            assert occurrence.result_summary == "The run settled"
            assert occurrence.revision == 2
            assert verification_count == 2
        finally:
            release_readback.set()
            await calling_client.aclose()
            await database.dispose()

    asyncio.run(_exercise())


def test_orphan_recovery_continues_after_one_occurrence_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected stale report is isolated so the next orphan can still be reconciled."""
    builder = ScheduledTestBuilder(root=tmp_path)
    due_at_ms = now_epoch_ms() + 60_000
    dispatch_started_at_ms = due_at_ms + 1_000
    run_ids = (
        _DAG_RUN_ID,
        "00000000-0000-0000-0000-000000000003",
    )
    with builder.client() as client:
        created = client.post(_SCHEDULES, json=builder.request(due_ms=due_at_ms))
        assert created.status_code == status.HTTP_200_OK, created.text
        schedules = SchedulesResponse.model_validate_json(created.content).schedules
        assert len(schedules) == 1
        schedule_id = schedules[0].schedule_id

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        reported_occurrences: list[str] = []

        async def _inspect_dag_run(
            *,
            run_app: DagRunApplication,
            workspace_id: UUID,
            dag_run_id: UUID,
            retry_base_seconds: float = 0.5,
            deadline: float | None,
        ) -> OrchestrationOutcomeDto[DagRunInspectionResponseDict]:
            del run_app, retry_base_seconds, deadline
            payload: JsonObject = {
                "run": run_payload(
                    workspace_id=str(workspace_id),
                    dag_run_id=str(dag_run_id),
                    state="SETTLED",
                    created_at_ms=dispatch_started_at_ms,
                ),
                "members": [
                    member_payload(
                        workspace_id=str(workspace_id),
                        dag_run_id=str(dag_run_id),
                    )
                ],
                "verdicts": [],
                "acceptanceCriteria": [],
                "driverStatus": "IDLE",
                "terminalDisposition": "DELIVERED",
                "terminalSummary": "The run settled",
            }
            return OrchestrationOutcomeDto(
                status_code=status.HTTP_200_OK,
                body_kind=UpstreamReplyKind.RESULT,
                response=parse_dag_run_inspection(
                    value=payload,
                    expected_workspace_id=workspace_id,
                    expected_dag_run_id=dag_run_id,
                ),
            )

        async def _report_occurrence(
            *,
            database: ConsoleDatabase,
            orchestration_calling: OrchestrationCalling,
            occurrence_id: str,
            claim_token: str,
            report_status: ScheduleReportStatusEnum,
            execution_id: str | None,
            error: str | None,
            result_summary: str | None,
            settlement_quality: SettlementQualityEnum | None,
        ) -> None:
            del database, orchestration_calling, claim_token, report_status
            del execution_id, error, result_summary, settlement_quality
            if occurrence_id == "occ-orphan-conflict":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Schedule occurrence changed during source readback",
                )
            reported_occurrences.append(occurrence_id)

        monkeypatch.setattr(
            "app.console.application.hub.schedule.console_schedule_reconciler_app.inspect_dag_run_with_backoff",
            _inspect_dag_run,
        )
        monkeypatch.setattr(
            "app.console.application.hub.schedule.console_schedule_reconciler_app.report_occurrence_transition",
            _report_occurrence,
        )
        calling_client = httpx.AsyncClient()
        calling = OrchestrationCalling(
            client=calling_client,
            base_url="https://orchestration.test",
            authorization=None,
            trace=None,
            session_id=None,
        )
        try:
            async with database.create_session() as session:
                for index, dag_run_id in enumerate(run_ids):
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=(
                                "occ-orphan-conflict" if index == 0 else "occ-orphan-next"
                            ),
                            schedule_id=schedule_id,
                            trigger_key=f"due:orphan-{index}",
                            action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                            workspace_id=_WORKSPACE_ID,
                            workspace_name="General",
                            prompt_text="Inspect the scheduled task",
                            skill_ids_json=[],
                            execution_kind=ScheduleExecutionKindEnum.DAG.value,
                            status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                            due_at_ms=due_at_ms,
                            created_at_ms=due_at_ms,
                            updated_at_ms=due_at_ms,
                            revision=1,
                            executor_id=str(uuid4()),
                            claim_token=str(uuid4()),
                            dispatch_started_at_ms=dispatch_started_at_ms,
                            execution_id=dag_run_id,
                            error=None,
                            result_summary=None,
                            safe_mode_tick=False,
                        )
                    )
                await session.commit()

            reattached: dict[str, asyncio.Task[None]] = {}
            await reattach_orphaned_running_schedule_occurrences(
                database=database,
                orchestration_caller_factory=lambda: calling,
                active_occurrence_ids=set(),
                timeout_floor_seconds=10.0,
                track_task=reattached.__setitem__,
            )
            assert reattached == {}
            assert reported_occurrences == ["occ-orphan-next"]
        finally:
            await calling_client.aclose()
            await database.dispose()

    asyncio.run(_exercise())


def test_monitor_scheduled_dag_retries_transient_polls_and_aborts_on_timeout(
    tmp_path: Path,
) -> None:
    """Verify poll loop survives <=5 transient failures, aborts on timeout, and raises past 5."""
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()

        try:
            # Case A: 2 transient errors (httpx.ConnectError + HTTP 503), then SETTLED
            inspect_attempts = 0

            def _retry_handler(request: httpx.Request) -> httpx.Response:
                nonlocal inspect_attempts
                inspect_attempts += 1
                if inspect_attempts == 1:
                    raise httpx.ConnectError("transient network drop", request=request)
                if inspect_attempts == 2:
                    return httpx.Response(
                        status.HTTP_503_SERVICE_UNAVAILABLE, json={"error": "busy"}
                    )
                payload: JsonObject = {
                    "run": run_payload(
                        workspace_id=_WORKSPACE_ID,
                        dag_run_id=_DAG_RUN_ID,
                        state="SETTLED",
                        created_at_ms=500,
                    ),
                    "members": [member_payload(workspace_id=_WORKSPACE_ID, dag_run_id=_DAG_RUN_ID)],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE",
                    "terminalDisposition": "DELIVERED",
                    "settlementQuality": "FULL",
                }
                return httpx.Response(status.HTTP_200_OK, json=payload)

            tok_a = str(uuid4())
            async with database.create_session() as session:
                session.add(
                    ScheduledOccurrenceORM(
                        occurrence_id="occ-retry-ok",
                        schedule_id="sched-mon",
                        trigger_key="due:1",
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="Quant",
                        prompt_text="Check",
                        skill_ids_json=[],
                        execution_kind=ScheduleExecutionKindEnum.DAG.value,
                        status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                        due_at_ms=100,
                        created_at_ms=100,
                        updated_at_ms=100,
                        revision=1,
                        executor_id=str(uuid4()),
                        claim_token=tok_a,
                        dispatch_started_at_ms=50,
                        execution_id=_DAG_RUN_ID,
                        error=None,
                        result_summary=None,
                    )
                )
                await session.commit()

            async with httpx.AsyncClient(transport=httpx.MockTransport(_retry_handler)) as cli_a:
                calling_a = OrchestrationCalling(
                    client=cli_a,
                    base_url="https://orch.test",
                    authorization=None,
                    trace=None,
                    session_id=None,
                )
                await monitor_scheduled_dag_until_terminal(
                    database=database,
                    orchestration_calling=calling_a,
                    workspace_id=UUID(_WORKSPACE_ID),
                    dag_run_id=UUID(_DAG_RUN_ID),
                    occurrence_id="occ-retry-ok",
                    claim_token=tok_a,
                    initial_run_state="ACTIVE",
                    initial_driver_status="RUNNING",
                    initial_terminal_disposition=None,
                    initial_terminal_summary=None,
                    initially_reported_running=True,
                    timeout_floor_seconds=10.0,
                    max_tick_duration_seconds=10,
                )
            assert inspect_attempts == 4
            async with database.create_session() as session:
                occ_a = await session.get(ScheduledOccurrenceORM, "occ-retry-ok")
                assert occ_a is not None
                assert occ_a.status == ScheduleOccurrenceStatusEnum.COMPLETED.value

            # Case B: >5 consecutive 503 errors fails loudly
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, text="down")
                )
            ) as cli_b:
                calling_b = OrchestrationCalling(
                    client=cli_b,
                    base_url="https://orch.test",
                    authorization=None,
                    trace=None,
                    session_id=None,
                )
                with pytest.raises(RuntimeError, match="transient"):
                    await monitor_scheduled_dag_until_terminal(
                        database=database,
                        orchestration_calling=calling_b,
                        workspace_id=UUID(_WORKSPACE_ID),
                        dag_run_id=UUID(_DAG_RUN_ID),
                        occurrence_id="occ-retry-ok",
                        claim_token=tok_a,
                        initial_run_state="ACTIVE",
                        initial_driver_status="RUNNING",
                        initial_terminal_disposition=None,
                        initial_terminal_summary=None,
                        initially_reported_running=True,
                        timeout_floor_seconds=10.0,
                        max_tick_duration_seconds=10,
                    )

            # Case C: Timebox timeout calls explicit abort and settles occurrence as FAILED
            aborted_called = False
            run_state_c = "ACTIVE"

            def _timeout_handler(request: httpx.Request) -> httpx.Response:
                nonlocal aborted_called, run_state_c
                if request.method == "POST" and request.url.path.endswith("/abort"):
                    aborted_called = True
                    run_state_c = "ABORTED"
                    return httpx.Response(
                        status.HTTP_200_OK,
                        json=run_payload(
                            workspace_id=_WORKSPACE_ID,
                            dag_run_id=_DAG_RUN_ID,
                            state="ABORTED",
                            created_at_ms=500,
                        ),
                    )
                payload: JsonObject = {
                    "run": run_payload(
                        workspace_id=_WORKSPACE_ID,
                        dag_run_id=_DAG_RUN_ID,
                        state=run_state_c,
                        created_at_ms=500,
                    ),
                    "members": [member_payload(workspace_id=_WORKSPACE_ID, dag_run_id=_DAG_RUN_ID)],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE" if run_state_c == "ABORTED" else "RUNNING",
                    "terminalDisposition": None,
                }
                return httpx.Response(status.HTTP_200_OK, json=payload)

            tok_c = str(uuid4())
            async with database.create_session() as session:
                session.add(
                    ScheduledOccurrenceORM(
                        occurrence_id="occ-timeout-abort",
                        schedule_id="sched-mon",
                        trigger_key="due:2",
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="Quant",
                        prompt_text="Check",
                        skill_ids_json=[],
                        execution_kind=ScheduleExecutionKindEnum.DAG.value,
                        status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                        due_at_ms=100,
                        created_at_ms=100,
                        updated_at_ms=100,
                        revision=1,
                        executor_id=str(uuid4()),
                        claim_token=tok_c,
                        dispatch_started_at_ms=50,
                        execution_id=_DAG_RUN_ID,
                        error=None,
                        result_summary=None,
                    )
                )
                await session.commit()

            async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout_handler)) as cli_c:
                calling_c = OrchestrationCalling(
                    client=cli_c,
                    base_url="https://orch.test",
                    authorization=None,
                    trace=None,
                    session_id=None,
                )
                await monitor_scheduled_dag_until_terminal(
                    database=database,
                    orchestration_calling=calling_c,
                    workspace_id=UUID(_WORKSPACE_ID),
                    dag_run_id=UUID(_DAG_RUN_ID),
                    occurrence_id="occ-timeout-abort",
                    claim_token=tok_c,
                    initial_run_state="ACTIVE",
                    initial_driver_status="RUNNING",
                    initial_terminal_disposition=None,
                    initial_terminal_summary=None,
                    initially_reported_running=True,
                    timeout_floor_seconds=10.0,
                    max_tick_duration_seconds=0,
                )
            assert aborted_called
            async with database.create_session() as session:
                occ_c = await session.get(ScheduledOccurrenceORM, "occ-timeout-abort")
                assert occ_c is not None
                assert occ_c.status == ScheduleOccurrenceStatusEnum.FAILED.value
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_tier0_multi_window_skip_forced_audit_and_scout_miss(tmp_path: Path) -> None:
    """Verify 1h/24h/7d zero-cost skip, every-K forced full audit, and scout_miss tracking."""
    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        try:
            async with database.create_session() as session:
                session.add(
                    ScheduleORM(
                        schedule_id="sched-tier0",
                        title="Tier0 Scout",
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="ws",
                        prompt_text="Check spread",
                        cron_expression="*/5 * * * *",
                        frequency_label="Every 5 min",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=None,
                        last_run_status=None,
                        created_at_ms=_BASE_NOW_MS - 600_000,
                        updated_at_ms=_BASE_NOW_MS - 600_000,
                        team_id=None,
                        team_name=None,
                        organization_id=None,
                        organizer_profile_id=None,
                        organizer_name=None,
                        organizer_role=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        escalation_reason=None,
                        inject_prior_summary=False,
                        trigger_json=json.dumps(
                            {"kind": "cron", "cron_expression": "*/5 * * * *", "timezone": "UTC"}
                        ),
                        action_json=build_dag_action_json(
                            workspace_id=_WORKSPACE_ID,
                            workspace_host_path=str(tmp_path),
                        ),
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=_BASE_NOW_MS,
                        admission_revision=1,
                        on_parked=ScheduleOnParkedPolicyEnum.SKIP.value,
                        last_healthy_at_ms=None,
                        deadman_alerted_at_ms=_BASE_NOW_MS - 1_000,
                        consecutive_failures=0,
                        consecutive_degraded_count=0,
                        max_consecutive_failures=3,
                        circuit_open_at_ms=None,
                        max_tick_duration_seconds=None,
                        forced_full_audit_every_k=2,
                        tier0_tick_count=0,
                        tier0_scout_miss_count=0,
                        tier0_state_json={
                            "thresholds_bps": {"1h": 10, "24h": 50, "7d": 150},
                            "windows_bps": {"1h": 2, "24h": 10, "7d": 30},
                        },
                    )
                )
                await session.commit()

                # Tick 1 with active deadman alert must NOT zero-cost skip.
                await admit_due_schedule_occurrences(session=session, now_ms=_BASE_NOW_MS, limit=10)
                first_occ = (
                    await session.scalars(
                        select(ScheduledOccurrenceORM).where(
                            ScheduledOccurrenceORM.schedule_id == "sched-tier0"
                        )
                    )
                ).one()
                assert first_occ.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
                # Mark first complete and clear deadman; next tick (2) is forced full audit.
                first_occ.status = ScheduleOccurrenceStatusEnum.COMPLETED.value
                sched = await session.get(ScheduleORM, "sched-tier0")
                assert sched is not None
                sched.deadman_alerted_at_ms = None
                sched.next_run_at_ms = _BASE_NOW_MS + 300_000
                await session.commit()

                await admit_due_schedule_occurrences(
                    session=session, now_ms=_BASE_NOW_MS + 300_000, limit=10
                )
                occs = list(
                    await session.scalars(
                        select(ScheduledOccurrenceORM)
                        .where(ScheduledOccurrenceORM.schedule_id == "sched-tier0")
                        .order_by(ScheduledOccurrenceORM.due_at_ms.asc())
                    )
                )
                forced_occ = occs[-1]
                assert forced_occ.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
                assert "[TIER0_FORCED_FULL_AUDIT]" in forced_occ.prompt_text
                # Complete forced audit with non-NO_TRADE summary -> scout_miss increments.
                forced_occ.status = ScheduleOccurrenceStatusEnum.DISPATCHING.value
                forced_occ.claim_token = str(uuid4())
                forced_occ.dispatch_started_at_ms = 50
                await session.commit()

                def _settled_handler(request: httpx.Request) -> httpx.Response:
                    payload: JsonObject = {
                        "run": run_payload(
                            workspace_id=_WORKSPACE_ID,
                            dag_run_id=_DAG_RUN_ID,
                            state="SETTLED",
                        ),
                        "members": [
                            member_payload(workspace_id=_WORKSPACE_ID, dag_run_id=_DAG_RUN_ID)
                        ],
                        "verdicts": [],
                        "acceptanceCriteria": [],
                        "driverStatus": "IDLE",
                        "terminalDisposition": None,
                        "terminalSummary": "ACTION_REQUIRED: regime shift detected",
                    }
                    return httpx.Response(status.HTTP_200_OK, json=payload)

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(_settled_handler), base_url="https://orch.test"
                ) as cli:
                    calling = OrchestrationCalling(
                        client=cli,
                        base_url="https://orch.test",
                        authorization=None,
                        trace=None,
                        session_id=None,
                    )
                    await report_schedule_occurrence(
                        session=session,
                        occurrence_id=forced_occ.occurrence_id,
                        payload=ReportScheduleOccurrenceRequest(
                            claim_token=UUID(forced_occ.claim_token),
                            status=ScheduleReportStatusEnum.COMPLETED,
                            execution_id=_DAG_RUN_ID,
                            error=None,
                            result_summary="ACTION_REQUIRED: regime shift detected",
                            settlement_quality=None,
                        ),
                        now_ms=_BASE_NOW_MS + 310_000,
                        orchestration_calling=calling,
                    )
                # Tick 3 (below all thresholds, not divisible by 2) -> zero-cost skip COMPLETED.
                sched = await session.get(ScheduleORM, "sched-tier0", populate_existing=True)
                assert sched is not None
                assert sched.tier0_scout_miss_count == 1
                sched.next_run_at_ms = _BASE_NOW_MS + 600_000
                await session.commit()
                await admit_due_schedule_occurrences(
                    session=session, now_ms=_BASE_NOW_MS + 600_000, limit=10
                )
                occs = list(
                    await session.scalars(
                        select(ScheduledOccurrenceORM)
                        .where(ScheduledOccurrenceORM.schedule_id == "sched-tier0")
                        .order_by(ScheduledOccurrenceORM.due_at_ms.asc())
                    )
                )
                skipped_occ = occs[-1]
                assert skipped_occ.status == ScheduleOccurrenceStatusEnum.COMPLETED.value
                assert skipped_occ.result_summary is not None
                assert "[TIER0_ZERO_COST_SKIP]" in skipped_occ.result_summary
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_indeterminate_settlement_parks_occurrence_and_deadman_shows_in_circuits(
    tmp_path: Path,
) -> None:
    """INDETERMINATE maps to PARKED and deadman-alerted schedules appear without open circuit."""
    from app.console.application.hub.console_project_organization_app import (
        load_open_schedule_circuits,
    )
    from app.console.application.hub.console_scheduled_run_app import create_manual_occurrence
    from app.console.application.hub.schedule.console_schedule_dag_monitor_app import (
        INDETERMINATE_PARKED_ERROR,
    )

    builder = ScheduledTestBuilder(root=tmp_path)

    async def _exercise() -> None:
        await ensure_test_schema(database_url=builder.database_url)
        database = builder.database()
        await database.ensure_schema()
        try:
            async with database.create_session() as session:
                session.add(
                    ScheduleORM(
                        schedule_id="sched-indet",
                        title="Indeterminate Check",
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="ws",
                        prompt_text="Run check",
                        cron_expression="*/5 * * * *",
                        frequency_label="Every 5 min",
                        skill_package_id=None,
                        enabled=True,
                        last_run_at_ms=None,
                        last_run_status=None,
                        created_at_ms=_BASE_NOW_MS,
                        updated_at_ms=_BASE_NOW_MS,
                        team_id=None,
                        team_name=None,
                        organization_id=None,
                        organizer_profile_id=None,
                        organizer_name=None,
                        organizer_role=None,
                        created_by_kind="user",
                        source_session_id=None,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        escalation_reason=None,
                        inject_prior_summary=False,
                        trigger_json=json.dumps(
                            {"kind": "cron", "cron_expression": "*/5 * * * *", "timezone": "UTC"}
                        ),
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        skill_ids_json=[],
                        package_skill_ids_json=[],
                        next_run_at_ms=None,
                        admission_revision=1,
                        on_parked=ScheduleOnParkedPolicyEnum.SAFE_MODE_TICK.value,
                        last_healthy_at_ms=_BASE_NOW_MS - 10_000,
                        deadman_alerted_at_ms=_BASE_NOW_MS,
                        consecutive_failures=0,
                        consecutive_degraded_count=2,
                        max_consecutive_failures=3,
                        circuit_open_at_ms=None,
                        max_tick_duration_seconds=None,
                    )
                )
                claim_tok = str(uuid4())
                session.add(
                    ScheduledOccurrenceORM(
                        occurrence_id="occ-indet",
                        schedule_id="sched-indet",
                        trigger_key="due:indet",
                        action_json=build_dag_action_json(workspace_id=_WORKSPACE_ID),
                        workspace_id=_WORKSPACE_ID,
                        workspace_name="ws",
                        prompt_text="Run check",
                        skill_ids_json=[],
                        execution_kind=ScheduleExecutionKindEnum.DAG.value,
                        status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                        due_at_ms=_BASE_NOW_MS,
                        created_at_ms=_BASE_NOW_MS,
                        updated_at_ms=_BASE_NOW_MS,
                        revision=1,
                        executor_id=str(uuid4()),
                        claim_token=claim_tok,
                        dispatch_started_at_ms=50,
                        execution_id=_DAG_RUN_ID,
                        error=None,
                        result_summary=None,
                    )
                )
                await session.commit()

            # Dead-man alerted schedule with circuit_open_at_ms=None must be included.
            circuits = await load_open_schedule_circuits(database=database)
            assert len(circuits) == 1
            assert circuits[0].schedule_id == "sched-indet"
            assert circuits[0].circuit_open_at_ms is None
            assert circuits[0].deadman_alerted_at_ms == _BASE_NOW_MS
            assert circuits[0].consecutive_degraded_count == 2

            # Orphaned RUNNING DAG occurrence re-attached on runner tick settles INDETERMINATE -> PARKED.
            def _handler(request: httpx.Request) -> httpx.Response:
                payload: JsonObject = {
                    "run": run_payload(
                        workspace_id=_WORKSPACE_ID,
                        dag_run_id=_DAG_RUN_ID,
                        state="ABORTED",
                    ),
                    "members": [member_payload(workspace_id=_WORKSPACE_ID, dag_run_id=_DAG_RUN_ID)],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                    "driverStatus": "IDLE",
                    "terminalDisposition": None,
                    "terminalSummary": None,
                    "settlementQuality": "INDETERMINATE",
                }
                return httpx.Response(status.HTTP_200_OK, json=payload)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_handler), base_url="https://orch.test"
            ) as cli:
                from app.console.application.hub.console_project_lock_registry import (
                    KeyedProjectLockRegistry,
                )
                from app.shared.api_calling_box.forge_calling import ForgeCalling
                from app.shared.api_calling_box.runner_calling import RunnerCalling
                from tests.shared.gateway_test_builder import GatewaySettingsBuilder

                calling = OrchestrationCalling(
                    client=cli,
                    base_url="https://orch.test",
                    authorization=None,
                    trace=None,
                    session_id=None,
                )
                forge_calling = ForgeCalling(
                    client=cli,
                    base_url="https://forge.test/api/v1",
                    authorization=None,
                    trace=None,
                )
                runner_calling = RunnerCalling(client=cli, base_url="http://127.0.0.1:8800")
                runner = console_schedule_runner.ConsoleScheduleRunner(
                    database=database,
                    runtime_settings=GatewaySettingsBuilder().build_runtime(),
                    runner_calling=runner_calling,
                    lock_registry=KeyedProjectLockRegistry(),
                    forge_caller_factory=lambda: forge_calling,
                    orchestration_caller_factory=lambda: calling,
                )
                runner._reconciled = True
                await runner._run_tick()
                await runner.aclose()

            async with database.create_session() as session:
                occ = await session.get(ScheduledOccurrenceORM, "occ-indet")
                assert occ is not None
                assert occ.status == ScheduleOccurrenceStatusEnum.PARKED.value
                assert occ.error == INDETERMINATE_PARKED_ERROR

                # Manual run while PARKED with SAFE_MODE_TICK sets safe_mode_tick=True.
                manual = await create_manual_occurrence(
                    session=session,
                    schedule_id="sched-indet",
                    request_id=uuid4(),
                    now_ms=_BASE_NOW_MS + 1000,
                )
                manual_row = await session.get(ScheduledOccurrenceORM, manual.occurrence_id)
                assert manual_row is not None
                assert manual_row.safe_mode_tick is True
        finally:
            await database.dispose()

    asyncio.run(_exercise())


def test_schedule_daemon_survives_a_failed_tick_and_still_owns_its_spawned_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tick that raises after spawning keeps the daemon polling and the task cancellable."""

    async def _exercise() -> None:
        polled_again = asyncio.Event()
        spawned: list[asyncio.Task[None]] = []

        class _Database:
            async def ensure_schema(self) -> None:
                if spawned:
                    polled_again.set()

        async def _spawn_then_fail(
            *, track_task: OccurrenceTaskTracker, **_rest: JsonValue
        ) -> None:
            if not spawned:
                spawned.append(asyncio.create_task(asyncio.Event().wait()))
                track_task("occ-1", spawned[0])
                runner.wake()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="schedule deleted")

        monkeypatch.setattr(
            console_schedule_runner, "reconcile_interrupted_schedule_occurrences", _spawn_then_fail
        )
        runner = console_schedule_runner.ConsoleScheduleRunner(
            database=_Database(),
            runtime_settings=GatewaySettingsBuilder().build_runtime(),
            runner_calling=None,
            lock_registry=KeyedProjectLockRegistry(),
            forge_caller_factory=lambda: None,
            orchestration_caller_factory=lambda: None,
        )
        runner.start()
        await asyncio.wait_for(polled_again.wait(), timeout=5.0)
        assert not spawned[0].done()
        await runner.aclose()
        assert spawned[0].cancelled()

    asyncio.run(_exercise())


def test_schedule_write_lock_reports_only_contention_as_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A busy workspace is BLOCKED before launch; a launch failure keeps its own error."""
    monkeypatch.setattr(console_project_lock_registry, "_LOCK_WAIT_TIMEOUT_SECONDS", 0.02)
    registry = KeyedProjectLockRegistry()

    def hold() -> AbstractAsyncContextManager[None]:
        return _maybe_hold_ephemeral_write_lock(
            lock_registry=registry, workspace_id="ws", write_enabled=True
        )

    async def _exercise() -> None:
        launch_error = HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT)
        with pytest.raises(HTTPException) as launch_failure:
            async with hold():
                with pytest.raises(ScheduleBlockedPreflightError, match="blocked_authority"):
                    async with hold():
                        pass
                raise launch_error
        assert launch_failure.value is launch_error

    asyncio.run(_exercise())
