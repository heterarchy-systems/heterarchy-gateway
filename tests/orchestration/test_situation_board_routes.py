"""Boundary tests for G7 project Situation Board (Project-First Phase 3, Packet B)."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue, ValidationError

from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    GatewaySituationBoardItemSchema,
    ProjectSituationBoardResponse,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleCreatorKindEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
)
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
)
from tests.shared.postgres_test_schema import IsolatedPostgresSchema

_PROJECTS_PATH = "/diagnostics/console/projects"

_PROJECT_ADOPTED_ID = "11111111-1111-7111-8111-111111111111"
_WORKSPACE_ADOPTED_ID = "22222222-2222-7222-8222-222222222222"
_PROJECT_DIRECT_ID = "33333333-3333-7333-8333-333333333333"
_PROJECT_OTHER_ID = "44444444-4444-7444-8444-444444444444"
_PROJECT_UNKNOWN_ID = "55555555-5555-7555-8555-555555555555"
_ORG_ID = "66666666-6666-7666-8666-666666666666"
_TEAM_ID = "77777777-7777-7777-8777-777777777777"
_DAG_RUN_ID = "88888888-8888-7888-8888-888888888888"
_MISSION_ID = "99999999-9999-7999-8999-999999999999"
_DECISION_ID = "aaaaaaaa-aaaa-7aaa-8aaa-aaaaaaaaaaaa"


@dataclass(frozen=True, slots=True, kw_only=True)
class _SeedSchedule:
    schedule_id: str
    title: str
    workspace_id: str | None
    enabled: bool
    approval_state: str
    created_at_ms: int
    updated_at_ms: int
    team_id: str | None = None
    team_name: str | None = None
    organization_id: str | None = None
    escalation_reason: str | None = None
    next_run_at_ms: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class _SeedOccurrence:
    occurrence_id: str
    schedule_id: str
    workspace_id: str | None
    status: str
    created_at_ms: int
    updated_at_ms: int
    execution_id: str | None = None
    error: str | None = None
    result_summary: str | None = None


def _b7_path(*, workspace_id: str) -> str:
    return f"/internal/v1/workspaces/{workspace_id}/situation-board"


def _g7_path(*, project_id: str) -> str:
    return f"/orchestrations/projects/{project_id}/situation-board"


def _drill_down_wire(
    *,
    target: str,
    dag_run_id: str | None = None,
    organization_id: str | None = None,
    team_id: str | None = None,
    decision_id: str | None = None,
    mission_id: str | None = None,
    discussion_session_id: str | None = None,
    schedule_id: str | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "target": target,
        "dagRunId": dag_run_id,
        "organizationId": organization_id,
        "teamId": team_id,
        "decisionId": decision_id,
        "missionId": mission_id,
        "discussionSessionId": discussion_session_id,
        "scheduleId": schedule_id,
    }
    return result


def _b7_item_wire(
    *,
    item_id: str,
    kind: str,
    bucket: str,
    wait_reason: str,
    title: str,
    state_label: str,
    subject_id: str,
    started_at_ms: int,
    last_activity_at_ms: int,
    drill_down: dict[str, JsonValue],
    waiting_owner_since_ms: int | None = None,
    next_deadline_at_ms: int | None = None,
    team_id: str | None = None,
    team_name: str | None = None,
    organization_id: str | None = None,
    artifact_hint: str | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "itemId": item_id,
        "kind": kind,
        "bucket": bucket,
        "waitReason": wait_reason,
        "title": title,
        "stateLabel": state_label,
        "statusDetail": None,
        "teamId": team_id,
        "teamName": team_name,
        "organizationId": organization_id,
        "subjectId": subject_id,
        "artifactHint": artifact_hint,
        "startedAtMs": started_at_ms,
        "waitingOwnerSinceMs": waiting_owner_since_ms,
        "lastActivityAtMs": last_activity_at_ms,
        "nextDeadlineAtMs": next_deadline_at_ms,
        "drillDown": drill_down,
    }
    return result


def _b7_upcoming_wire(
    *,
    event_id: str,
    kind: str,
    title: str,
    due_at_ms: int,
    team_id: str | None = None,
    team_name: str | None = None,
    item_id: str | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "eventId": event_id,
        "kind": kind,
        "title": title,
        "dueAtMs": due_at_ms,
        "teamId": team_id,
        "teamName": team_name,
        "itemId": item_id,
    }
    return result


def _counts_wire(
    *,
    needs_owner: int = 0,
    ready_for_review: int = 0,
    in_progress: int = 0,
    blocked: int = 0,
    completed: int = 0,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "needsOwner": needs_owner,
        "readyForReview": ready_for_review,
        "inProgress": in_progress,
        "blocked": blocked,
        "completed": completed,
    }
    return result


def _b7_board_wire(
    *,
    workspace_id: str,
    organization_id: str | None = _ORG_ID,
    organization_name: str | None = "Core Org",
    counts: dict[str, JsonValue],
    items: Sequence[dict[str, JsonValue]] = (),
    upcoming: Sequence[dict[str, JsonValue]] = (),
) -> dict[str, JsonValue]:
    item_list: list[JsonValue] = list(items)
    upcoming_list: list[JsonValue] = list(upcoming)
    result: dict[str, JsonValue] = {
        "workspaceId": workspace_id,
        "organizationId": organization_id,
        "organizationName": organization_name,
        "generatedAtMs": 1700000999000,
        "counts": counts,
        "items": item_list,
        "upcoming": upcoming_list,
    }
    return result


def _register_project(
    client: TestClient,
    *,
    host_path: Path,
    project_id: str,
    display_name: str,
) -> None:
    host_path.mkdir(exist_ok=True)
    response = client.post(
        _PROJECTS_PATH,
        json={"project_id": project_id, "display_name": display_name, "host_path": str(host_path)},
    )
    assert response.status_code == status.HTTP_200_OK, response.text


def _seed_schedules_and_occurrences(
    *,
    database_url: str,
    schedules: list[_SeedSchedule],
    occurrences: list[_SeedOccurrence],
) -> None:
    async def _insert() -> None:
        settings = GatewaySettingsBuilder().with_database_url(database_url).build_database()
        database = ConsoleDatabase.from_settings(settings=settings)
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                for sched in schedules:
                    session.add(
                        ScheduleORM(
                            schedule_id=sched.schedule_id,
                            title=sched.title,
                            workspace_id=sched.workspace_id,
                            workspace_name="Workspace",
                            prompt_text="Run check",
                            cron_expression="0 * * * *",
                            frequency_label="Hourly",
                            skill_package_id=None,
                            enabled=sched.enabled,
                            last_run_at_ms=None,
                            last_run_status=None,
                            created_at_ms=sched.created_at_ms,
                            updated_at_ms=sched.updated_at_ms,
                            team_id=sched.team_id,
                            team_name=sched.team_name,
                            organization_id=sched.organization_id,
                            created_by_kind=ScheduleCreatorKindEnum.USER.value,
                            source_session_id=None,
                            approval_state=sched.approval_state,
                            escalation_reason=sched.escalation_reason,
                            inject_prior_summary=False,
                            trigger_json=None,
                            action_json=None,
                            skill_ids_json=[],
                            package_skill_ids_json=[],
                            next_run_at_ms=sched.next_run_at_ms,
                            admission_revision=1,
                        )
                    )
                await session.flush()
                for occ in occurrences:
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=occ.occurrence_id,
                            schedule_id=occ.schedule_id,
                            trigger_key=f"trigger-{occ.occurrence_id}",
                            action_json="{}",
                            workspace_id=occ.workspace_id,
                            workspace_name="Workspace",
                            prompt_text="Run check",
                            skill_ids_json=[],
                            execution_kind=ScheduleExecutionKindEnum.CHAT.value,
                            status=occ.status,
                            due_at_ms=occ.created_at_ms,
                            created_at_ms=occ.created_at_ms,
                            updated_at_ms=occ.updated_at_ms,
                            revision=1,
                            executor_id=None,
                            claim_token=None,
                            dispatch_started_at_ms=None,
                            execution_id=occ.execution_id,
                            error=occ.error,
                            result_summary=occ.result_summary,
                        )
                    )
                await session.commit()
        finally:
            await database.dispose()

    asyncio.run(_insert())


def test_adopted_project_merges_b7_and_all_schedule_states_in_canonical_order(
    tmp_path: Path,
) -> None:
    """G7 resolves adopted workspace, merges all schedule states, recounts, and preserves order."""
    b7_items: list[dict[str, JsonValue]] = [
        _b7_item_wire(
            item_id=f"decision:{_DECISION_ID}",
            kind="GOVERNANCE_DECISION",
            bucket="NEEDS_OWNER",
            wait_reason="OWNER_DECISION",
            title="Approve Recall Review",
            state_label="OPEN",
            subject_id=_DECISION_ID,
            started_at_ms=1_700_000_020_000,
            waiting_owner_since_ms=1_700_000_020_000,
            last_activity_at_ms=1_700_000_020_000,
            organization_id=_ORG_ID,
            team_id=_TEAM_ID,
            team_name="Core Team",
            drill_down=_drill_down_wire(
                target="DECISION_INBOX",
                organization_id=_ORG_ID,
                team_id=_TEAM_ID,
                decision_id=_DECISION_ID,
            ),
        ),
        _b7_item_wire(
            item_id=f"dag_run:{_DAG_RUN_ID}",
            kind="DAG_RUN",
            bucket="READY_FOR_REVIEW",
            wait_reason="OWNER_SETTLEMENT",
            title="Ship Release Candidate",
            state_label="CANDIDATE_READY",
            subject_id=_DAG_RUN_ID,
            started_at_ms=1_700_000_015_000,
            waiting_owner_since_ms=1_700_000_060_000,
            last_activity_at_ms=1_700_000_060_000,
            organization_id=_ORG_ID,
            team_id=_TEAM_ID,
            team_name="Core Team",
            artifact_hint="cand-42",
            drill_down=_drill_down_wire(target="DAG_RUN", dag_run_id=_DAG_RUN_ID),
        ),
        _b7_item_wire(
            item_id=f"mission:{_MISSION_ID}",
            kind="MISSION",
            bucket="IN_PROGRESS",
            wait_reason="NONE",
            title="Platform Stability Mission",
            state_label="STARTED",
            subject_id=_MISSION_ID,
            started_at_ms=1_700_000_030_000,
            last_activity_at_ms=1_700_000_050_000,
            next_deadline_at_ms=1_700_000_500_000,
            organization_id=_ORG_ID,
            team_id=_TEAM_ID,
            team_name="Core Team",
            drill_down=_drill_down_wire(
                target="MISSION",
                organization_id=_ORG_ID,
                team_id=_TEAM_ID,
                mission_id=_MISSION_ID,
            ),
        ),
        _b7_item_wire(
            item_id="discussion:disc-blocked",
            kind="DISCUSSION",
            bucket="BLOCKED",
            wait_reason="BUDGET_LIMIT",
            title="Architecture Debate",
            state_label="PAUSED",
            subject_id="disc-blocked",
            started_at_ms=1_700_000_025_000,
            last_activity_at_ms=1_700_000_045_000,
            drill_down=_drill_down_wire(target="DISCUSSION", discussion_session_id="disc-blocked"),
        ),
        _b7_item_wire(
            item_id="discussion:disc-done",
            kind="DISCUSSION",
            bucket="COMPLETED",
            wait_reason="NONE",
            title="Retrospective",
            state_label="COMPLETED",
            subject_id="disc-done",
            started_at_ms=1_700_000_005_000,
            last_activity_at_ms=1_700_000_090_000,
            drill_down=_drill_down_wire(target="DISCUSSION", discussion_session_id="disc-done"),
        ),
    ]
    b7_upcoming: list[dict[str, JsonValue]] = [
        _b7_upcoming_wire(
            event_id=f"mission:{_MISSION_ID}:T1",
            kind="MISSION_SUBMISSION_CUTOFF",
            title="Platform Stability Mission cutoff",
            due_at_ms=1_700_000_500_000,
            team_id=_TEAM_ID,
            team_name="Core Team",
            item_id=f"mission:{_MISSION_ID}",
        ),
    ]
    b7_payload = _b7_board_wire(
        workspace_id=_WORKSPACE_ADOPTED_ID,
        counts=_counts_wire(
            needs_owner=1,
            ready_for_review=1,
            in_progress=1,
            blocked=1,
            completed=1,
        ),
        items=b7_items,
        upcoming=b7_upcoming,
    )

    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _b7_path(workspace_id=_WORKSPACE_ADOPTED_ID)): (
                        status.HTTP_200_OK,
                        b7_payload,
                    )
                },
                on_match=None,
            )
        )
        with builder.build_client() as client:
            _register_project(
                client,
                host_path=tmp_path / "adopted",
                project_id=_PROJECT_ADOPTED_ID,
                display_name="Adopted Project",
            )
            _register_project(
                client,
                host_path=tmp_path / "other",
                project_id=_PROJECT_OTHER_ID,
                display_name="Other Project",
            )
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_WORKSPACE_ADOPTED_ID, _PROJECT_ADOPTED_ID),
            )
            _seed_schedules_and_occurrences(
                database_url=pg_schema.database_url,
                schedules=[
                    _SeedSchedule(
                        schedule_id="sched-pending",
                        title="Pending CEO Schedule",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        enabled=False,
                        approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value,
                        created_at_ms=1_700_000_010_000,
                        updated_at_ms=1_700_000_010_000,
                        team_id=_TEAM_ID,
                        team_name="Core Team",
                        organization_id=_ORG_ID,
                        escalation_reason="High frequency write",
                    ),
                    _SeedSchedule(
                        schedule_id="sched-unknown",
                        title="Unknown Dispatch Schedule",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_011_000,
                        updated_at_ms=1_700_000_015_000,
                        team_id=_TEAM_ID,
                        team_name=None,
                        organization_id="not-a-uuid",
                    ),
                    _SeedSchedule(
                        schedule_id="sched-waiting",
                        title="Waiting Executor Schedule",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_012_000,
                        updated_at_ms=1_700_000_022_000,
                        team_id=_TEAM_ID,
                        team_name="Core Team",
                        organization_id=_ORG_ID,
                        next_run_at_ms=1_700_000_400_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-running",
                        title="Running Schedule",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_013_000,
                        updated_at_ms=1_700_000_035_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-blocked",
                        title="Blocked Schedule",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_014_000,
                        updated_at_ms=1_700_000_040_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-completed",
                        title="Completed Schedule",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_015_000,
                        updated_at_ms=1_700_000_110_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-rejected",
                        title="Rejected Schedule",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        enabled=False,
                        approval_state=ScheduleApprovalStateEnum.REJECTED.value,
                        created_at_ms=1_700_000_016_000,
                        updated_at_ms=1_700_000_070_000,
                        escalation_reason="Denied by owner",
                    ),
                    _SeedSchedule(
                        schedule_id="sched-idle-future",
                        title="Idle Future Schedule",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_017_000,
                        updated_at_ms=1_700_000_017_000,
                        team_id=_TEAM_ID,
                        team_name="Core Team",
                        next_run_at_ms=1_700_000_600_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-disabled-idle",
                        title="Disabled Never Run",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        enabled=False,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_018_000,
                        updated_at_ms=1_700_000_018_000,
                        next_run_at_ms=1_700_000_700_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-other-project",
                        title="Other Project Schedule",
                        workspace_id=_PROJECT_OTHER_ID,
                        enabled=False,
                        approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value,
                        created_at_ms=1_700_000_001_000,
                        updated_at_ms=1_700_000_001_000,
                    ),
                    _SeedSchedule(
                        schedule_id="sched-null-workspace",
                        title="Null Workspace Schedule",
                        workspace_id=None,
                        enabled=False,
                        approval_state=ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value,
                        created_at_ms=1_700_000_002_000,
                        updated_at_ms=1_700_000_002_000,
                    ),
                ],
                occurrences=[
                    _SeedOccurrence(
                        occurrence_id="occ-unknown-1",
                        schedule_id="sched-unknown",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                        created_at_ms=1_700_000_024_000,
                        updated_at_ms=1_700_000_025_000,
                        execution_id="exec-unk-1",
                        error="Runner disconnected",
                    ),
                    _SeedOccurrence(
                        occurrence_id="occ-unknown-older-done",
                        schedule_id="sched-unknown",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.COMPLETED.value,
                        created_at_ms=1_700_000_005_000,
                        updated_at_ms=1_700_000_006_000,
                    ),
                    _SeedOccurrence(
                        occurrence_id="occ-waiting",
                        schedule_id="sched-waiting",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
                        created_at_ms=1_700_000_021_000,
                        updated_at_ms=1_700_000_022_000,
                    ),
                    _SeedOccurrence(
                        occurrence_id="occ-running",
                        schedule_id="sched-running",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.RUNNING.value,
                        created_at_ms=1_700_000_035_000,
                        updated_at_ms=1_700_000_038_000,
                        execution_id="exec-run-9",
                    ),
                    _SeedOccurrence(
                        occurrence_id="occ-blocked",
                        schedule_id="sched-blocked",
                        workspace_id=_PROJECT_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.BLOCKED.value,
                        created_at_ms=1_700_000_020_000,
                        updated_at_ms=1_700_000_040_000,
                        error="Skill preflight failed",
                    ),
                    _SeedOccurrence(
                        occurrence_id="occ-completed",
                        schedule_id="sched-completed",
                        workspace_id=_WORKSPACE_ADOPTED_ID,
                        status=ScheduleOccurrenceStatusEnum.COMPLETED.value,
                        created_at_ms=1_700_000_080_000,
                        updated_at_ms=1_700_000_110_000,
                        execution_id="exec-done-7",
                        result_summary="가" * 3_000,
                    ),
                ],
            )
            response = client.get(_g7_path(project_id=_PROJECT_ADOPTED_ID))
            assert response.status_code == status.HTTP_200_OK, response.text
            body = response.json()

    validated = ProjectSituationBoardResponse.model_validate(body)
    assert validated.project_id == _PROJECT_ADOPTED_ID
    assert validated.project_name == "Adopted Project"
    assert str(validated.workspace_id) == _WORKSPACE_ADOPTED_ID
    assert body["counts"] == {
        "needsOwner": 3,
        "readyForReview": 1,
        "inProgress": 3,
        "blocked": 2,
        "completed": 3,
    }
    assert [(item["bucket"], item["itemId"]) for item in body["items"]] == [
        ("NEEDS_OWNER", "schedule:sched-pending"),
        ("NEEDS_OWNER", f"decision:{_DECISION_ID}"),
        ("NEEDS_OWNER", "schedule:sched-unknown"),
        ("READY_FOR_REVIEW", f"dag_run:{_DAG_RUN_ID}"),
        ("IN_PROGRESS", "schedule:sched-waiting"),
        ("IN_PROGRESS", f"mission:{_MISSION_ID}"),
        ("IN_PROGRESS", "schedule:sched-running"),
        ("BLOCKED", "schedule:sched-blocked"),
        ("BLOCKED", "discussion:disc-blocked"),
        ("COMPLETED", "schedule:sched-completed"),
        ("COMPLETED", "discussion:disc-done"),
        ("COMPLETED", "schedule:sched-rejected"),
    ]
    items_by_id = {item["itemId"]: item for item in body["items"]}
    assert "schedule:sched-idle-future" not in items_by_id
    assert "schedule:sched-disabled-idle" not in items_by_id
    assert "schedule:sched-other-project" not in items_by_id
    assert "schedule:sched-null-workspace" not in items_by_id

    summary = items_by_id["schedule:sched-completed"]["statusDetail"]
    assert len(summary) <= 2_500
    assert summary.endswith(f"전체 3000자 중 앞 {summary.count('가')}자만 남김]")

    pending_item = items_by_id["schedule:sched-pending"]
    assert pending_item["waitReason"] == "OWNER_DECISION"
    assert pending_item["stateLabel"] == "PENDING_CEO_APPROVAL"
    assert pending_item["teamId"] == _TEAM_ID
    assert pending_item["teamName"] == "Core Team"
    assert pending_item["drillDown"] == _drill_down_wire(
        target="SCHEDULE",
        organization_id=_ORG_ID,
        team_id=_TEAM_ID,
        schedule_id="sched-pending",
    )

    unknown_item = items_by_id["schedule:sched-unknown"]
    assert unknown_item["waitReason"] == "DISPATCH_UNKNOWN"
    assert unknown_item["waitingOwnerSinceMs"] == 1_700_000_025_000
    assert unknown_item["teamId"] is None
    assert unknown_item["teamName"] is None
    assert unknown_item["organizationId"] is None
    assert unknown_item["artifactHint"] == "exec-unk-1"

    waiting_item = items_by_id["schedule:sched-waiting"]
    assert waiting_item["waitReason"] == "WAITING_EXECUTOR"
    assert waiting_item["nextDeadlineAtMs"] == 1_700_000_400_000
    assert items_by_id["schedule:sched-running"]["waitReason"] == "NONE"
    assert items_by_id["schedule:sched-blocked"]["waitReason"] == "SCHEDULE_BLOCKED"
    assert items_by_id["schedule:sched-rejected"]["stateLabel"] == "REJECTED"

    assert [
        (event["eventId"], event["kind"], event["dueAtMs"], event["itemId"])
        for event in body["upcoming"]
    ] == [
        (
            "schedule:sched-waiting:NEXT",
            "SCHEDULE_NEXT_RUN",
            1_700_000_400_000,
            "schedule:sched-waiting",
        ),
        (
            f"mission:{_MISSION_ID}:T1",
            "MISSION_SUBMISSION_CUTOFF",
            1_700_000_500_000,
            f"mission:{_MISSION_ID}",
        ),
        ("schedule:sched-idle-future:NEXT", "SCHEDULE_NEXT_RUN", 1_700_000_600_000, None),
    ]


def test_direct_project_resolution_upcoming_cap_and_unknown_project_404_skip_orchestration(
    tmp_path: Path,
) -> None:
    """Direct project uses project_id as workspace, caps upcoming at 64, and 404 skips B7."""
    calls: list[str] = []
    b7_mission_item = _b7_item_wire(
        item_id=f"mission:{_MISSION_ID}",
        kind="MISSION",
        bucket="IN_PROGRESS",
        wait_reason="NONE",
        title="Cap Mission",
        state_label="STARTED",
        subject_id=_MISSION_ID,
        started_at_ms=1_700_000_000_000,
        last_activity_at_ms=1_700_000_000_000,
        organization_id=_ORG_ID,
        team_id=_TEAM_ID,
        team_name="Core Team",
        drill_down=_drill_down_wire(
            target="MISSION",
            organization_id=_ORG_ID,
            team_id=_TEAM_ID,
            mission_id=_MISSION_ID,
        ),
    )
    b7_upcoming = [
        _b7_upcoming_wire(
            event_id=f"mission:{_MISSION_ID}:EV-{index:02d}",
            kind="MISSION_CHECKPOINT",
            title=f"Checkpoint {index}",
            due_at_ms=1_700_001_000_000 + index,
            item_id=f"mission:{_MISSION_ID}",
        )
        for index in range(64)
    ]
    b7_payload = _b7_board_wire(
        workspace_id=_PROJECT_DIRECT_ID,
        counts=_counts_wire(in_progress=1),
        items=[b7_mission_item],
        upcoming=b7_upcoming,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == _b7_path(workspace_id=_PROJECT_DIRECT_ID):
            return httpx.Response(status.HTTP_200_OK, json=b7_payload)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unexpected"})

    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_handler(handler)
        )
        with builder.build_client() as client:
            unknown = client.get(_g7_path(project_id=_PROJECT_UNKNOWN_ID))
            assert unknown.status_code == status.HTTP_404_NOT_FOUND, unknown.text
            assert unknown.json()["code"] == "PROJECT_NOT_FOUND"
            assert unknown.json()["retryable"] is False
            assert calls == []

            _register_project(
                client,
                host_path=tmp_path / "direct",
                project_id=_PROJECT_DIRECT_ID,
                display_name="Direct Project",
            )
            calls.clear()
            _seed_schedules_and_occurrences(
                database_url=pg_schema.database_url,
                schedules=[
                    _SeedSchedule(
                        schedule_id="sched-soon",
                        title="Soon Schedule",
                        workspace_id=_PROJECT_DIRECT_ID,
                        enabled=True,
                        approval_state=ScheduleApprovalStateEnum.APPROVED.value,
                        created_at_ms=1_700_000_000_000,
                        updated_at_ms=1_700_000_000_000,
                        next_run_at_ms=1_700_000_500_000,
                    )
                ],
                occurrences=[],
            )
            ok = client.get(_g7_path(project_id=_PROJECT_DIRECT_ID))
            assert ok.status_code == status.HTTP_200_OK, ok.text
            body = ok.json()

    assert calls == [_b7_path(workspace_id=_PROJECT_DIRECT_ID)]
    assert body["workspaceId"] == _PROJECT_DIRECT_ID
    assert len(body["upcoming"]) == 64
    assert body["upcoming"][0]["eventId"] == "schedule:sched-soon:NEXT"
    assert body["upcoming"][0]["itemId"] is None


def test_g7_passes_through_upstream_errors_once_and_fails_closed_on_malformed_b7(
    tmp_path: Path,
) -> None:
    """Upstream 400/503 pass through once; transport/timeout/schema violations fail closed."""
    expected_b7_path = _b7_path(workspace_id=_PROJECT_DIRECT_ID)
    envelope_cases: dict[str, tuple[int, JsonValue]] = {
        "invalid_identity_400": (
            status.HTTP_400_BAD_REQUEST,
            {"code": "INVALID_IDENTITY", "message": "bad workspace id", "retryable": False},
        ),
        "unavailable_503": (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"code": "ORCHESTRATION_UNAVAILABLE", "message": "catalog down", "retryable": True},
        ),
    }

    with IsolatedPostgresSchema() as pg_schema:
        with (
            GatewayTestClientBuilder().with_database_url(pg_schema.database_url).build_client()
        ) as setup_client:
            _register_project(
                setup_client,
                host_path=tmp_path / "errors",
                project_id=_PROJECT_DIRECT_ID,
                display_name="Error Project",
            )

        for label, (upstream_status, upstream_body) in envelope_cases.items():
            calls = 0

            def envelope_handler(
                request: httpx.Request,
                _s: int = upstream_status,
                _b: JsonValue = upstream_body,
            ) -> httpx.Response:
                nonlocal calls
                if request.url.path == expected_b7_path:
                    calls += 1
                    return httpx.Response(_s, json=_b)
                return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

            with (
                GatewayTestClientBuilder()
                .with_database_url(pg_schema.database_url)
                .with_handler(envelope_handler)
                .build_client()
            ) as client:
                reply = client.get(_g7_path(project_id=_PROJECT_DIRECT_ID))
            assert reply.status_code == upstream_status, (label, reply.text)
            assert reply.json() == upstream_body, label
            assert calls == 1, label

        def transport_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        for exc_handler, expected_status, expected_code in (
            (transport_handler, status.HTTP_502_BAD_GATEWAY, "orchestration_transport_error"),
            (timeout_handler, status.HTTP_504_GATEWAY_TIMEOUT, "orchestration_timeout"),
        ):
            with (
                GatewayTestClientBuilder()
                .with_database_url(pg_schema.database_url)
                .with_handler(exc_handler)
                .build_client()
            ) as client:
                reply = client.get(_g7_path(project_id=_PROJECT_DIRECT_ID))
            assert reply.status_code == expected_status, reply.text
            assert reply.json()["code"] == expected_code

        leaked_schedule_item = _b7_item_wire(
            item_id="schedule:leaked",
            kind="SCHEDULE",
            bucket="IN_PROGRESS",
            wait_reason="NONE",
            title="Leaked Schedule",
            state_label="RUNNING",
            subject_id="leaked",
            started_at_ms=100,
            last_activity_at_ms=100,
            drill_down=_drill_down_wire(target="SCHEDULE", schedule_id="leaked"),
        )
        valid_discussion_early = _b7_item_wire(
            item_id="discussion:early",
            kind="DISCUSSION",
            bucket="IN_PROGRESS",
            wait_reason="NONE",
            title="Early",
            state_label="RUNNING",
            subject_id="early",
            started_at_ms=100,
            last_activity_at_ms=100,
            drill_down=_drill_down_wire(target="DISCUSSION", discussion_session_id="early"),
        )
        valid_discussion_late = _b7_item_wire(
            item_id="discussion:late",
            kind="DISCUSSION",
            bucket="IN_PROGRESS",
            wait_reason="NONE",
            title="Late",
            state_label="RUNNING",
            subject_id="late",
            started_at_ms=200,
            last_activity_at_ms=200,
            drill_down=_drill_down_wire(target="DISCUSSION", discussion_session_id="late"),
        )
        bad_payloads: dict[str, tuple[int, JsonValue]] = {
            "extra_root_key": (
                status.HTTP_200_OK,
                {
                    **_b7_board_wire(workspace_id=_PROJECT_DIRECT_ID, counts=_counts_wire()),
                    "unexpectedKey": True,
                },
            ),
            "schedule_leaked_from_b7": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(in_progress=1),
                    items=[leaked_schedule_item],
                ),
            ),
            "schedule_next_run_leaked_from_b7": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(),
                    upcoming=[
                        _b7_upcoming_wire(
                            event_id="schedule:leaked:NEXT",
                            kind="SCHEDULE_NEXT_RUN",
                            title="Leaked Next",
                            due_at_ms=500,
                        )
                    ],
                ),
            ),
            "mismatched_counts": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(in_progress=2),
                    items=[valid_discussion_early],
                ),
            ),
            "wrong_workspace_id": (
                status.HTTP_200_OK,
                _b7_board_wire(workspace_id=_PROJECT_OTHER_ID, counts=_counts_wire()),
            ),
            "unpaired_organization": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    organization_id=_ORG_ID,
                    organization_name=None,
                    counts=_counts_wire(),
                ),
            ),
            "missing_waiting_owner_since": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(needs_owner=1),
                    items=[
                        _b7_item_wire(
                            item_id="discussion:no-wait",
                            kind="DISCUSSION",
                            bucket="NEEDS_OWNER",
                            wait_reason="OWNER_DECISION",
                            title="Missing Clock",
                            state_label="PENDING_EXTENSION",
                            subject_id="no-wait",
                            started_at_ms=100,
                            waiting_owner_since_ms=None,
                            last_activity_at_ms=100,
                            drill_down=_drill_down_wire(
                                target="DISCUSSION", discussion_session_id="no-wait"
                            ),
                        )
                    ],
                ),
            ),
            "last_activity_before_started": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(in_progress=1),
                    items=[
                        _b7_item_wire(
                            item_id="discussion:bad-clock",
                            kind="DISCUSSION",
                            bucket="IN_PROGRESS",
                            wait_reason="NONE",
                            title="Bad Clock",
                            state_label="RUNNING",
                            subject_id="bad-clock",
                            started_at_ms=200,
                            last_activity_at_ms=100,
                            drill_down=_drill_down_wire(
                                target="DISCUSSION", discussion_session_id="bad-clock"
                            ),
                        )
                    ],
                ),
            ),
            "out_of_order_items": (
                status.HTTP_200_OK,
                _b7_board_wire(
                    workspace_id=_PROJECT_DIRECT_ID,
                    counts=_counts_wire(in_progress=2),
                    items=[valid_discussion_late, valid_discussion_early],
                ),
            ),
            "plain_404": (status.HTTP_404_NOT_FOUND, "Not Found"),
        }

        for label, (upstream_status, bad_body) in bad_payloads.items():

            def bad_handler(
                request: httpx.Request,
                _s: int = upstream_status,
                _b: JsonValue = bad_body,
            ) -> httpx.Response:
                if request.url.path == expected_b7_path:
                    if isinstance(_b, str):
                        return httpx.Response(_s, text=_b)
                    return httpx.Response(_s, json=_b)
                return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

            with (
                GatewayTestClientBuilder()
                .with_database_url(pg_schema.database_url)
                .with_handler(bad_handler)
                .build_client()
            ) as client:
                reply = client.get(_g7_path(project_id=_PROJECT_DIRECT_ID))
            assert reply.status_code == status.HTTP_502_BAD_GATEWAY, (label, reply.text)
            assert reply.json()["code"] == "orchestration_invalid_payload", label


def test_g7_rejects_decision_inbox_without_decision_id() -> None:
    """Decision Inbox drill-downs must identify the governance decision they open."""
    item = _b7_item_wire(
        item_id=f"decision:{_DECISION_ID}",
        kind="GOVERNANCE_DECISION",
        bucket="NEEDS_OWNER",
        wait_reason="OWNER_DECISION",
        title="Owner decision",
        state_label="OPEN",
        subject_id=_DECISION_ID,
        started_at_ms=1_700_000_000_000,
        waiting_owner_since_ms=1_700_000_000_000,
        last_activity_at_ms=1_700_000_000_000,
        organization_id=_ORG_ID,
        drill_down=_drill_down_wire(
            target="DECISION_INBOX",
            organization_id=_ORG_ID,
        ),
    )

    with pytest.raises(ValidationError):
        GatewaySituationBoardItemSchema.model_validate(item)
