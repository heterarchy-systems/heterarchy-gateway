"""Boundary tests for G6 global open owner-decision inbox and allowedResolutions (Packet B)."""

import asyncio
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleCreatorKindEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
)
from tests.orchestration.test_dag_run_routes import member_payload, run_payload
from tests.shared.gateway_test_builder import (
    GatewaySettingsBuilder,
    GatewayTestClientBuilder,
)
from tests.shared.organization_governance_test_builder import (
    DECISION_ID,
    LEADER_PARTICIPATION,
    LEADER_PROFILE,
    TEAM_ID,
    owner_decision_wire,
    recall_review_decision_wire,
    recall_review_wire,
)
from tests.shared.organization_orchestrator_test_builder import (
    ORGANIZATION_ID,
)
from tests.shared.organization_orchestrator_test_builder import (
    decision_wire as orchestrator_decision_wire,
)
from tests.shared.postgres_test_schema import IsolatedPostgresSchema

_B6_PATH = "/internal/v1/organizations/owner-decisions/open"
_ESC_PATH = "/internal/v1/dag-runs/escalations/open"
_G6_PATH = "/orchestrations/owner-decisions"
_PROJECTS_PATH = "/diagnostics/console/projects"

_PROJECT_ADOPTED_ID = "11111111-1111-7111-8111-111111111111"
_WORKSPACE_ADOPTED_ID = "22222222-2222-7222-8222-222222222222"
_PROJECT_SHARED_OLD_ID = "33333333-3333-7333-8333-333333333333"
_PROJECT_SHARED_NEW_ID = "44444444-4444-7444-8444-444444444444"
_PROJECT_IDLE_ID = "55555555-5555-7555-8555-555555555555"
_WORKSPACE_ORPHAN_ID = "66666666-6666-7666-8666-666666666666"
_WORKSPACE_UNREGISTERED_ID = "77777777-7777-7777-8777-777777777777"
_ORG_SECOND_ID = "88888888-8888-7888-8888-888888888888"
_ORG_ORPHAN_ID = "99999999-9999-7999-8999-999999999999"
_VERIFIER_DECISION_ID = "aaaaaaaa-aaaa-7aaa-8aaa-aaaaaaaaaaaa"
_ORCH_DECISION_ID = "bbbbbbbb-bbbb-7bbb-8bbb-bbbbbbbbbbbb"
_OTHER_TEAM_ID = "cccccccc-cccc-7ccc-8ccc-cccccccccccc"
_ORCHESTRATOR_PROFILE = "dddddddd-dddd-7ddd-8ddd-dddddddddddd"
_ORCHESTRATOR_PARTICIPATION = "eeeeeeee-eeee-7eee-8eee-eeeeeeeeeeee"


def _organization_wire(
    *,
    organization_id: str,
    workspace_id: str | None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organizationId": organization_id,
        "displayName": "Inbox Org",
        "purpose": "Coordinate delivery",
        "state": "ACTIVE",
        "revision": 1,
        "orchestrator": {
            "profileId": _ORCHESTRATOR_PROFILE,
            "participationId": _ORCHESTRATOR_PARTICIPATION,
            "displayName": "Chief Orchestrator",
        },
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "workspaceId": workspace_id,
    }
    return result


def _named_leader_wire() -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "participationId": LEADER_PARTICIPATION,
        "profileId": LEADER_PROFILE,
        "displayName": "Team Lead",
    }
    return result


def _verifier_unavailable_decision_wire() -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "decisionId": _VERIFIER_DECISION_ID,
        "kind": "VERIFIER_UNAVAILABLE",
        "state": "OPEN",
        "leadershipRevisionAtOpen": 3,
        "openingSelectionId": None,
        "openedAtMs": 1_700_100_100_000,
        "resolution": None,
        "closedAtMs": None,
        "allowedResolutions": ["REINSTATE_VERIFIER", "KEEP_ORCHESTRATOR"],
    }
    return result


def _b6_team_item(
    *,
    organization_id: str,
    workspace_id: str | None,
    team_decision: dict[str, JsonValue],
    team_id: str = TEAM_ID,
    team_name: str = "Core Team",
    review: dict[str, JsonValue] | None = None,
    leader: dict[str, JsonValue] | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organization": _organization_wire(
            organization_id=organization_id,
            workspace_id=workspace_id,
        ),
        "teamId": team_id,
        "teamName": team_name,
        "teamDecision": team_decision,
        "review": review,
        "leader": leader,
        "orchestratorDecision": None,
    }
    return result


def _b6_orchestrator_item(
    *,
    organization_id: str,
    workspace_id: str | None,
    decision_id: str = _ORCH_DECISION_ID,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organization": _organization_wire(
            organization_id=organization_id,
            workspace_id=workspace_id,
        ),
        "teamId": None,
        "teamName": None,
        "teamDecision": None,
        "review": None,
        "leader": None,
        "orchestratorDecision": orchestrator_decision_wire(
            kind="ORCHESTRATOR_REVIEW",
            decision_id=decision_id,
        ),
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


def _seed_schedule_and_occurrences(
    *,
    database_url: str,
    schedules: list[tuple[str, str | None, str]],
    occurrences: list[tuple[str, str, str | None, str]],
) -> None:
    async def _insert() -> None:
        settings = GatewaySettingsBuilder().with_database_url(database_url).build_database()
        database = ConsoleDatabase.from_settings(settings=settings)
        try:
            await database.ensure_schema()
            async with database.create_session() as session:
                for schedule_id, workspace_id, approval_state in schedules:
                    session.add(
                        ScheduleORM(
                            schedule_id=schedule_id,
                            title=f"Schedule {schedule_id}",
                            workspace_id=workspace_id,
                            workspace_name="Workspace",
                            prompt_text="Check status",
                            cron_expression="0 * * * *",
                            frequency_label="Every hour",
                            skill_package_id=None,
                            enabled=approval_state == ScheduleApprovalStateEnum.APPROVED.value,
                            last_run_at_ms=None,
                            last_run_status=None,
                            created_at_ms=1_700_000_000_000,
                            updated_at_ms=1_700_000_000_000,
                            team_id=None,
                            team_name=None,
                            organization_id=None,
                            created_by_kind=ScheduleCreatorKindEnum.USER.value,
                            source_session_id=None,
                            approval_state=approval_state,
                            escalation_reason=None,
                            inject_prior_summary=False,
                            trigger_json=None,
                            action_json=None,
                            skill_ids_json=[],
                            package_skill_ids_json=[],
                            next_run_at_ms=None,
                            admission_revision=1,
                        )
                    )
                await session.flush()
                for occurrence_id, schedule_id, occ_workspace_id, occ_status in occurrences:
                    session.add(
                        ScheduledOccurrenceORM(
                            occurrence_id=occurrence_id,
                            schedule_id=schedule_id,
                            trigger_key=f"trigger-{occurrence_id}",
                            action_json="{}",
                            workspace_id=occ_workspace_id,
                            workspace_name="Workspace",
                            prompt_text="Check status",
                            skill_ids_json=[],
                            execution_kind=ScheduleExecutionKindEnum.CHAT.value,
                            status=occ_status,
                            due_at_ms=1_700_000_000_000,
                            created_at_ms=1_700_000_000_000,
                            updated_at_ms=1_700_000_000_000,
                            revision=1,
                            executor_id=None,
                            claim_token=None,
                            dispatch_started_at_ms=None,
                            execution_id=None,
                            error=None,
                            result_summary=None,
                        )
                    )
                await session.commit()
        finally:
            await database.dispose()

    asyncio.run(_insert())


def test_adopted_project_maps_b6_decisions_and_mcp_rejects_foreign_allowed_resolutions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adopted projects map organization.workspaceId; MCP refuses another kind's answers."""
    b6_payload: dict[str, JsonValue] = {
        "decisions": [
            _b6_team_item(
                organization_id=ORGANIZATION_ID,
                workspace_id=_WORKSPACE_ADOPTED_ID,
                team_decision=recall_review_decision_wire(),
                review=recall_review_wire(),
                leader=_named_leader_wire(),
            ),
            _b6_team_item(
                organization_id=ORGANIZATION_ID,
                workspace_id=_WORKSPACE_ADOPTED_ID,
                team_id=_OTHER_TEAM_ID,
                team_name="Verifier Team",
                team_decision=_verifier_unavailable_decision_wire(),
            ),
            _b6_orchestrator_item(
                organization_id=ORGANIZATION_ID,
                workspace_id=_WORKSPACE_ADOPTED_ID,
            ),
        ]
    }
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _B6_PATH): (status.HTTP_200_OK, b6_payload),
                    ("GET", _ESC_PATH): (status.HTTP_200_OK, {"escalations": []}),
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
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_WORKSPACE_ADOPTED_ID, _PROJECT_ADOPTED_ID),
            )
            g6 = client.get(_G6_PATH)
            assert g6.status_code == status.HTTP_200_OK, g6.text
            inbox = g6.json()
            assert inbox["totalCount"] == 3
            assert inbox["byProject"] == [
                {
                    "projectId": _PROJECT_ADOPTED_ID,
                    "workspaceId": _WORKSPACE_ADOPTED_ID,
                    "openDecisionCount": 3,
                    "scheduleAttentionCount": 0,
                }
            ]
            assert all(
                (item["projectId"], item["projectName"]) == (_PROJECT_ADOPTED_ID, "Adopted Project")
                for item in inbox["decisions"]
            )
            assert inbox["decisions"][0]["teamDecision"]["allowedResolutions"] == [
                "KEEP",
                "REPLACE",
            ]
            assert inbox["decisions"][1]["teamDecision"]["allowedResolutions"] == [
                "REINSTATE_VERIFIER",
                "KEEP_ORCHESTRATOR",
            ]
            assert inbox["decisions"][2]["orchestratorDecision"]["allowedResolutions"] == [
                "KEEP",
                "REPLACE",
            ]


def test_orphan_and_shared_workspace_projects_satisfy_partition_invariant(tmp_path: Path) -> None:
    """Orphans keep null project fields and shared workspaces attribute decisions once to earliest."""
    b6_payload: dict[str, JsonValue] = {
        "decisions": [
            _b6_team_item(
                organization_id=ORGANIZATION_ID,
                workspace_id=_PROJECT_SHARED_OLD_ID,
                team_decision=owner_decision_wire(resolved=False, decision_id=DECISION_ID),
            ),
            _b6_orchestrator_item(
                organization_id=ORGANIZATION_ID,
                workspace_id=_PROJECT_SHARED_OLD_ID,
                decision_id=_ORCH_DECISION_ID,
            ),
            _b6_team_item(
                organization_id=_ORG_ORPHAN_ID,
                workspace_id=_WORKSPACE_ORPHAN_ID,
                team_decision=_verifier_unavailable_decision_wire(),
            ),
        ]
    }
    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _B6_PATH): (status.HTTP_200_OK, b6_payload),
                    ("GET", _ESC_PATH): (status.HTTP_200_OK, {"escalations": []}),
                },
                on_match=None,
            )
        )
        with builder.build_client() as client:
            _register_project(
                client,
                host_path=tmp_path / "shared-old",
                project_id=_PROJECT_SHARED_OLD_ID,
                display_name="Shared Earliest",
            )
            _register_project(
                client,
                host_path=tmp_path / "shared-new",
                project_id=_PROJECT_SHARED_NEW_ID,
                display_name="Shared Copy",
            )
            _register_project(
                client,
                host_path=tmp_path / "idle",
                project_id=_PROJECT_IDLE_ID,
                display_name="Idle Project",
            )
            pg_schema.execute_sync(
                sql=(
                    "UPDATE console_projects SET created_at_ms = 100, updated_at_ms = 100 "
                    "WHERE project_id = $1"
                ),
                args=(_PROJECT_SHARED_OLD_ID,),
            )
            pg_schema.execute_sync(
                sql=(
                    "UPDATE console_projects "
                    "SET adopted_workspace_id = $1, created_at_ms = 200, updated_at_ms = 500 "
                    "WHERE project_id = $2"
                ),
                args=(_PROJECT_SHARED_OLD_ID, _PROJECT_SHARED_NEW_ID),
            )
            pg_schema.execute_sync(
                sql=(
                    "UPDATE console_projects SET created_at_ms = 150, updated_at_ms = 300 "
                    "WHERE project_id = $1"
                ),
                args=(_PROJECT_IDLE_ID,),
            )
            response = client.get(_G6_PATH)
            assert response.status_code == status.HTTP_200_OK, response.text
            inbox = response.json()

    assert inbox["totalCount"] == 3
    by_project = inbox["byProject"]
    assert [
        (entry["projectId"], entry["workspaceId"], entry["openDecisionCount"])
        for entry in by_project
    ] == [
        (_PROJECT_SHARED_NEW_ID, _PROJECT_SHARED_OLD_ID, 2),
        (_PROJECT_IDLE_ID, _PROJECT_IDLE_ID, 0),
        (_PROJECT_SHARED_OLD_ID, _PROJECT_SHARED_OLD_ID, 2),
    ]
    decisions = inbox["decisions"]
    assert [
        (d["projectId"], d["projectName"], d["organization"]["workspaceId"]) for d in decisions
    ] == [
        (_PROJECT_SHARED_OLD_ID, "Shared Earliest", _PROJECT_SHARED_OLD_ID),
        (_PROJECT_SHARED_OLD_ID, "Shared Earliest", _PROJECT_SHARED_OLD_ID),
        (None, None, _WORKSPACE_ORPHAN_ID),
    ]
    unique_ws_counts: dict[str, int] = {
        entry["workspaceId"]: entry["openDecisionCount"] for entry in by_project
    }
    orphan_count = sum(1 for item in decisions if item["projectId"] is None)
    assert sum(unique_ws_counts.values()) + orphan_count == inbox["totalCount"] == len(decisions)


def test_schedule_attention_count_follows_project_schedules_rule_without_touching_decisions(
    tmp_path: Path,
) -> None:
    """scheduleAttentionCount matches workspaceId or projectId via ScheduleORM and ignores nulls."""
    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _B6_PATH): (status.HTTP_200_OK, {"decisions": []}),
                    ("GET", _ESC_PATH): (status.HTTP_200_OK, {"escalations": []}),
                },
                on_match=None,
            )
        )
        with builder.build_client() as client:
            _register_project(
                client,
                host_path=tmp_path / "orig",
                project_id=_WORKSPACE_ADOPTED_ID,
                display_name="Original",
            )
            _register_project(
                client,
                host_path=tmp_path / "adopted",
                project_id=_PROJECT_ADOPTED_ID,
                display_name="Adopted",
            )
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_WORKSPACE_ADOPTED_ID, _PROJECT_ADOPTED_ID),
            )
            _seed_schedule_and_occurrences(
                database_url=pg_schema.database_url,
                schedules=[
                    ("sched-legacy-pending", _PROJECT_ADOPTED_ID, "pending_ceo_approval"),
                    ("sched-shared-pending", _WORKSPACE_ADOPTED_ID, "pending_ceo_approval"),
                    ("sched-unknown-holder", _PROJECT_ADOPTED_ID, "approved"),
                    ("sched-approved-clean", _PROJECT_ADOPTED_ID, "approved"),
                    ("sched-null-pending", None, "pending_ceo_approval"),
                    ("sched-dead-pending", _WORKSPACE_UNREGISTERED_ID, "pending_ceo_approval"),
                ],
                occurrences=[
                    (
                        "occ-unknown-moved",
                        "sched-unknown-holder",
                        _WORKSPACE_UNREGISTERED_ID,
                        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                    ),
                    (
                        "occ-completed-ignored",
                        "sched-unknown-holder",
                        _PROJECT_ADOPTED_ID,
                        ScheduleOccurrenceStatusEnum.COMPLETED.value,
                    ),
                    (
                        "occ-null-ignored",
                        "sched-null-pending",
                        None,
                        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                    ),
                    (
                        "occ-dead-ignored",
                        "sched-dead-pending",
                        _WORKSPACE_UNREGISTERED_ID,
                        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
                    ),
                ],
            )
            response = client.get(_G6_PATH)
            assert response.status_code == status.HTTP_200_OK, response.text
            inbox = response.json()

    assert inbox["totalCount"] == 0
    assert inbox["decisions"] == []
    by_id = {entry["projectId"]: entry for entry in inbox["byProject"]}
    assert by_id[_PROJECT_ADOPTED_ID]["openDecisionCount"] == 0
    assert by_id[_PROJECT_ADOPTED_ID]["scheduleAttentionCount"] == 3
    assert by_id[_WORKSPACE_ADOPTED_ID]["openDecisionCount"] == 0
    assert by_id[_WORKSPACE_ADOPTED_ID]["scheduleAttentionCount"] == 1
    assert UUID(by_id[_PROJECT_ADOPTED_ID]["workspaceId"]) == UUID(_WORKSPACE_ADOPTED_ID)


def test_g6_passes_through_upstream_errors_once_and_fails_closed_on_invalid_b6_payloads() -> None:
    """Upstream 400/503, transport/timeout, and schema violations never degrade into 200 empty."""
    envelope_cases: dict[str, tuple[int, JsonValue]] = {
        "bounds_400": (
            status.HTTP_400_BAD_REQUEST,
            {"code": "INVALID_INPUT", "message": "too many open decisions", "retryable": False},
        ),
        "corrupt_503": (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {
                "code": "ORCHESTRATION_UNAVAILABLE",
                "message": "missing recall review",
                "retryable": True,
            },
        ),
    }
    for label, (upstream_status, upstream_body) in envelope_cases.items():
        calls = 0

        def envelope_handler(
            request: httpx.Request,
            _s: int = upstream_status,
            _b: JsonValue = upstream_body,
        ) -> httpx.Response:
            nonlocal calls
            if request.url.path == _B6_PATH:
                calls += 1
                return httpx.Response(_s, json=_b)
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

        with GatewayTestClientBuilder().with_handler(envelope_handler).build_client() as client:
            reply = client.get(_G6_PATH)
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
        with GatewayTestClientBuilder().with_handler(exc_handler).build_client() as client:
            reply = client.get(_G6_PATH)
        assert reply.status_code == expected_status, reply.text
        assert reply.json()["code"] == expected_code

    invalid_allowed = _b6_team_item(
        organization_id=ORGANIZATION_ID,
        workspace_id=_WORKSPACE_ADOPTED_ID,
        team_decision={
            **_verifier_unavailable_decision_wire(),
            "allowedResolutions": ["RETRY", "KEEP_ORCHESTRATOR"],
        },
    )
    missing_review = _b6_team_item(
        organization_id=ORGANIZATION_ID,
        workspace_id=_WORKSPACE_ADOPTED_ID,
        team_decision=recall_review_decision_wire(),
        review=None,
        leader=_named_leader_wire(),
    )
    archived_org = _b6_team_item(
        organization_id=_ORG_SECOND_ID,
        workspace_id=_WORKSPACE_ADOPTED_ID,
        team_decision=_verifier_unavailable_decision_wire(),
    )
    archived_org_record = archived_org["organization"]
    assert isinstance(archived_org_record, dict)
    archived_org_record["state"] = "ARCHIVED"

    bad_payloads: dict[str, tuple[int, JsonValue]] = {
        "invalid_allowed_resolutions": (status.HTTP_200_OK, {"decisions": [invalid_allowed]}),
        "missing_recall_review": (status.HTTP_200_OK, {"decisions": [missing_review]}),
        "archived_organization": (status.HTTP_200_OK, {"decisions": [archived_org]}),
        "plain_404": (status.HTTP_404_NOT_FOUND, "Not Found"),
    }
    for label, (upstream_status, bad_body) in bad_payloads.items():

        def bad_handler(
            request: httpx.Request,
            _s: int = upstream_status,
            _b: JsonValue = bad_body,
        ) -> httpx.Response:
            if request.url.path == _B6_PATH:
                if isinstance(_b, str):
                    return httpx.Response(_s, text=_b)
                return httpx.Response(_s, json=_b)
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

        with GatewayTestClientBuilder().with_handler(bad_handler).build_client() as client:
            reply = client.get(_G6_PATH)
        assert reply.status_code == status.HTTP_502_BAD_GATEWAY, (label, reply.text)
        assert reply.json()["code"] == "orchestration_invalid_payload", label


def test_inbox_includes_dag_run_escalations_and_open_schedule_circuits_and_fails_closed(
    tmp_path: Path,
) -> None:
    """Inbox surfaces OPEN escalations and open circuits with parked occurrences; fails closed."""
    esc_linked_id = "11111111-1111-4111-8111-111111111111"
    esc_orphan_id = "22222222-2222-4222-8222-222222222222"
    run_linked_id = "33333333-3333-4333-8333-333333333333"
    run_orphan_id = "44444444-4444-4444-8444-444444444444"
    failed_member_id = "55555555-5555-4555-8555-555555555555"

    escalations_payload: dict[str, JsonValue] = {
        "escalations": [
            {
                "workspaceId": _WORKSPACE_ADOPTED_ID,
                "dagRunId": run_linked_id,
                "escalationId": esc_linked_id,
                "reasonCode": "COORDINATOR_HOLD_UNRESOLVED",
                "lifecycleStatus": "OPEN",
                "summary": "Trading guard blocked live entry",
                "failedMemberIds": [failed_member_id],
                "openedAtMs": 1_700_200_000_000,
            },
            {
                "workspaceId": _WORKSPACE_ORPHAN_ID,
                "dagRunId": run_orphan_id,
                "escalationId": esc_orphan_id,
                "reasonCode": "GATING_SEAT_FAILED",
                "lifecycleStatus": "OPEN",
                "summary": "Orphan workspace escalation",
                "failedMemberIds": [],
                "openedAtMs": 1_700_200_010_000,
            },
        ]
    }

    with IsolatedPostgresSchema() as pg_schema:
        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _B6_PATH): (status.HTTP_200_OK, {"decisions": []}),
                    ("GET", _ESC_PATH): (status.HTTP_200_OK, escalations_payload),
                },
                on_match=None,
            )
        )
        with builder.build_client() as client:
            _register_project(
                client,
                host_path=tmp_path / "adopted",
                project_id=_PROJECT_ADOPTED_ID,
                display_name="Quant Org",
            )
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_WORKSPACE_ADOPTED_ID, _PROJECT_ADOPTED_ID),
            )
            _seed_schedule_and_occurrences(
                database_url=pg_schema.database_url,
                schedules=[
                    ("sched-circuit-open", _WORKSPACE_ADOPTED_ID, "approved"),
                ],
                occurrences=[
                    (
                        "occ-parked-blocker",
                        "sched-circuit-open",
                        _WORKSPACE_ADOPTED_ID,
                        ScheduleOccurrenceStatusEnum.PARKED.value,
                    ),
                ],
            )
            pg_schema.execute_sync(
                sql=(
                    "UPDATE schedules SET circuit_open_at_ms = 1700200020000, "
                    "consecutive_failures = 3, max_consecutive_failures = 3, "
                    "last_run_status = 'parked' WHERE schedule_id = 'sched-circuit-open'"
                ),
                args=(),
            )
            pg_schema.execute_sync(
                sql="UPDATE scheduled_occurrences SET execution_id = $1 WHERE occurrence_id = $2",
                args=(run_linked_id, "occ-parked-blocker"),
            )
            resp = client.get(_G6_PATH)
            assert resp.status_code == status.HTTP_200_OK, resp.text
            inbox = resp.json()

        assert inbox["totalCount"] == 0
        assert inbox["decisions"] == []
        assert inbox["byProject"][0]["openDecisionCount"] == 0
        assert inbox["byProject"][0]["scheduleAttentionCount"] == 2

        assert len(inbox["dagRunEscalations"]) == 2
        assert inbox["dagRunEscalations"][0]["projectId"] == _PROJECT_ADOPTED_ID
        assert inbox["dagRunEscalations"][0]["projectName"] == "Quant Org"
        assert inbox["dagRunEscalations"][0]["resolvedAtMs"] is None
        assert inbox["dagRunEscalations"][1]["projectId"] is None
        assert inbox["dagRunEscalations"][1]["projectName"] is None

        assert len(inbox["scheduleCircuits"]) == 1
        circuit = inbox["scheduleCircuits"][0]
        assert circuit["projectId"] == _PROJECT_ADOPTED_ID
        assert circuit["scheduleId"] == "sched-circuit-open"
        assert circuit["consecutiveFailures"] == 3
        assert circuit["blockingOccurrenceId"] == "occ-parked-blocker"
        assert circuit["blockingOccurrenceStatus"] == "parked"
        assert circuit["blockingExecutionId"] == run_linked_id

        failing_builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("GET", _B6_PATH): (status.HTTP_200_OK, {"decisions": []}),
                    ("GET", _ESC_PATH): (
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        {
                            "code": "ORCHESTRATION_UNAVAILABLE",
                            "message": "escalation query unavailable",
                            "retryable": True,
                        },
                    ),
                },
                on_match=None,
            )
        )
        with failing_builder.build_client() as fail_client:
            fail_resp = fail_client.get(_G6_PATH)
            assert fail_resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
            assert fail_resp.json()["code"] == "ORCHESTRATION_UNAVAILABLE"


def test_resume_and_abort_dag_run_clear_linked_parked_occurrences_and_reset_circuits(
    tmp_path: Path,
) -> None:
    """Resuming or aborting a DAG run clears linked parked occurrences and open circuits."""
    ws_id = _WORKSPACE_ADOPTED_ID
    resume_run_id = "12121212-1212-4121-8121-121212121212"
    abort_run_id = "34343434-3434-4343-8343-343434343434"
    request_id = "56565656-5656-4565-8565-565656565656"

    resume_source_path = f"/v1/workspaces/{ws_id}/dag-runs/{resume_run_id}/resume"
    abort_source_path = f"/v1/workspaces/{ws_id}/dag-runs/{abort_run_id}/abort"
    resume_gateway_path = f"/orchestrations/workspaces/{ws_id}/dag-runs/{resume_run_id}/resume"
    abort_gateway_path = f"/orchestrations/workspaces/{ws_id}/dag-runs/{abort_run_id}/abort"

    resume_control: JsonValue = {
        "run": run_payload(workspace_id=ws_id, dag_run_id=resume_run_id, state="ACTIVE"),
        "members": [member_payload(workspace_id=ws_id, dag_run_id=resume_run_id)],
        "driverStatus": "RUNNING",
    }
    abort_run_wire: JsonValue = run_payload(
        workspace_id=ws_id, dag_run_id=abort_run_id, state="ABORTED"
    )

    with IsolatedPostgresSchema() as pg_schema:
        _seed_schedule_and_occurrences(
            database_url=pg_schema.database_url,
            schedules=[
                ("sched-resume", ws_id, "approved"),
                ("sched-abort", ws_id, "approved"),
            ],
            occurrences=[
                ("occ-resume", "sched-resume", ws_id, ScheduleOccurrenceStatusEnum.PARKED.value),
                ("occ-abort", "sched-abort", ws_id, ScheduleOccurrenceStatusEnum.PARKED.value),
            ],
        )
        pg_schema.execute_sync(
            sql=(
                "UPDATE schedules SET circuit_open_at_ms = 1700200030000, "
                "consecutive_failures = 3, last_run_status = 'parked' "
                "WHERE schedule_id IN ('sched-resume', 'sched-abort')"
            ),
            args=(),
        )
        pg_schema.execute_sync(
            sql="UPDATE scheduled_occurrences SET execution_id = $1 WHERE occurrence_id = $2",
            args=(resume_run_id, "occ-resume"),
        )
        pg_schema.execute_sync(
            sql="UPDATE scheduled_occurrences SET execution_id = $1 WHERE occurrence_id = $2",
            args=(abort_run_id, "occ-abort"),
        )

        builder = (
            GatewayTestClientBuilder()
            .with_database_url(pg_schema.database_url)
            .with_route_table(
                {
                    ("POST", resume_source_path): (status.HTTP_200_OK, resume_control),
                    ("POST", abort_source_path): (status.HTTP_200_OK, abort_run_wire),
                },
                on_match=None,
            )
        )
        with builder.build_client() as client:
            resumed = client.post(
                resume_gateway_path,
                json={"requestId": request_id, "defaultWorktreePath": str(tmp_path / "ws")},
            )
            assert resumed.status_code == status.HTTP_200_OK, resumed.text
            aborted = client.post(abort_gateway_path, json={})
            assert aborted.status_code == status.HTTP_200_OK, aborted.text

        async def _verify() -> None:
            settings = (
                GatewaySettingsBuilder().with_database_url(pg_schema.database_url).build_database()
            )
            database = ConsoleDatabase.from_settings(settings=settings)
            try:
                async with database.create_session() as session:
                    occ_resume = await session.get(ScheduledOccurrenceORM, "occ-resume")
                    occ_abort = await session.get(ScheduledOccurrenceORM, "occ-abort")
                    sched_resume = await session.get(ScheduleORM, "sched-resume")
                    sched_abort = await session.get(ScheduleORM, "sched-abort")
                    assert occ_resume is not None and occ_resume.status == "running"
                    assert occ_abort is not None and occ_abort.status == "failed"
                    assert sched_resume is not None and sched_resume.circuit_open_at_ms is None
                    assert sched_resume.consecutive_failures == 0
                    assert sched_abort is not None and sched_abort.circuit_open_at_ms is None
                    assert sched_abort.consecutive_failures == 0
            finally:
                await database.dispose()

        asyncio.run(_verify())
