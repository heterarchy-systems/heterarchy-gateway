"""Contract tests for Organization stop controls, cascade team delete, CEO room, and org presets."""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import status
from sqlalchemy import select, update

from app.console.database.console_hub_orm import ScheduleORM
from app.console.utils.time_utils import now_epoch_ms
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from tests.shared.console_test_helpers import call_mcp_tool
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.scheduled_test_builder import ScheduledTestBuilder

_ORG_ID = "00000000-0000-7000-8000-000000000701"
_WORKSPACE_ID = "00000000-0000-7000-8000-000000000702"
_TEAM_A_ID = "00000000-0000-7000-8000-000000000711"
_TEAM_B_ID = "00000000-0000-7000-8000-000000000712"
_TEAM_OUTSIDE_ORG_ID = "00000000-0000-7000-8000-000000000713"
_DAG_RUN_ACTIVE_A = "00000000-0000-7000-8000-000000000721"
_DAG_RUN_ACTIVE_B = "00000000-0000-7000-8000-000000000722"
_DAG_RUN_SETTLED_A = "00000000-0000-7000-8000-000000000723"
_CEO_PROFILE_ID = "00000000-0000-7000-8000-000000000731"
_MEMBER_1_ID = "00000000-0000-7000-8000-000000000732"
_MEMBER_2_ID = "00000000-0000-7000-8000-000000000733"
_COLLAB_ID = "00000000-0000-7000-8000-000000000741"
_PACKET_ID = "00000000-0000-7000-8000-000000000742"


def _profile_wire(
    *,
    profile_id: str,
    display_name: str,
    cli_engine: str,
    model_id: str,
    effort: str,
    persona_skill_id: str | None,
    request_id: str,
    revision: int = 1,
) -> JsonObject:
    """Build a strict Orchestration ProfileResponse wire payload."""
    return {
        "profileId": profile_id,
        "requestId": request_id,
        "stableName": f"profile-{profile_id[-4:]}",
        "displayName": display_name,
        "providerFamily": "unbound",
        "preferredModel": model_id,
        "preferredReasoning": effort,
        "personaSkillId": persona_skill_id,
        "baseCapabilities": ["quant"],
        "lifecycleState": "active",
        "creationOrigin": "user_manual",
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "lastUsedAtMs": None,
        "revision": revision,
        "executionPreference": {
            "cliEngine": cli_engine,
            "preferredModel": model_id,
            "preferredReasoning": effort,
            "capabilities": ["quant"],
            "rolePromptDigestHex": None,
        },
    }


def _dag_run_wire(
    *,
    dag_run_id: str,
    state: str,
    team_id: str,
    title: str,
) -> JsonObject:
    """Build a strict DagRunSchema wire payload."""
    return {
        "dagRunId": dag_run_id,
        "workspaceId": _WORKSPACE_ID,
        "title": title,
        "state": state,
        "staffingPolicy": "MANUAL",
        "maxMembers": 4,
        "maxSpawnDepth": 2,
        "maxTotalTurns": 32,
        "totalTurnsUsed": 6,
        "requiredVerifierQuorum": 1,
        "baselineCommitOid": "a" * 40,
        "baselineTreeBlake3Hex": "b" * 64,
        "convergedCommitOid": None,
        "convergedTreeBlake3Hex": None,
        "convergedDiffDigestHex": None,
        "settlementRequestId": None,
        "revision": 2,
        "createdAtMs": 1_700_000_001_000,
        "updatedAtMs": 1_700_000_002_000,
        "replayed": False,
        "excludedModels": [],
        "teamId": team_id,
        "organizationId": _ORG_ID,
    }


def _team_entry_wire(
    *,
    team_id: str,
    name: str,
    purpose: str,
    max_members: int = 4,
    organization_id: str = _ORG_ID,
) -> JsonObject:
    """Build a strict OrganizationTeamDetailSchema wire payload."""
    return {
        "team": {
            "teamId": team_id,
            "workspaceId": organization_id,
            "name": name,
            "purpose": purpose,
            "state": "active",
            "revision": 1,
            "createdBy": {
                "key": "operator",
                "displayName": "Operator",
                "participationId": None,
                "profileId": None,
                "participantId": None,
                "sessionId": None,
            },
            "createdAtMs": 1_700_000_000_000,
            "updatedAtMs": 1_700_000_000_000,
            "formedAtMs": 1_700_000_000_000,
        },
        "maxMembers": max_members,
        "leadership": {
            "state": "LEADERLESS",
            "leaderParticipationId": None,
            "leaderProfileId": None,
            "revision": 1,
            "basis": "CREATED",
            "updatedAtMs": 1_700_000_000_000,
        },
        "members": [
            {
                "workspaceId": organization_id,
                "teamId": team_id,
                "participationId": "00000000-0000-7000-8000-000000000751",
                "profileId": _MEMBER_1_ID,
                "displayName": "스카우트",
                "role": "분석",
                "personaSkillId": "persona-micro-economist",
                "state": "joined",
                "revision": 1,
                "joinedAtMs": 1_700_000_000_000,
                "leftAtMs": None,
            },
            {
                "workspaceId": organization_id,
                "teamId": team_id,
                "participationId": "00000000-0000-7000-8000-000000000752",
                "profileId": _MEMBER_2_ID,
                "displayName": "설계자",
                "role": "전략",
                "personaSkillId": "persona-strategy-architect",
                "state": "joined",
                "revision": 1,
                "joinedAtMs": 1_700_000_000_000,
                "leftAtMs": None,
            },
        ],
    }


def _ledger_wire(
    *,
    include_teams: bool = True,
    workspace_id: str | None = _WORKSPACE_ID,
) -> JsonObject:
    """Build a strict OrganizationLedgerResponse wire payload."""
    teams: list[JsonValue] = (
        [_team_entry_wire(team_id=_TEAM_A_ID, name="7H 전술 알파 원팀", purpose="단기 알파")]
        if include_teams
        else []
    )
    return {
        "organization": {
            "organizationId": _ORG_ID,
            "displayName": "sky-quant-firm",
            "purpose": "퀀트 운용",
            "state": "ACTIVE",
            "revision": 1,
            "orchestrator": {
                "profileId": _CEO_PROFILE_ID,
                "participationId": "00000000-0000-7000-8000-000000000750",
                "displayName": "Team-Orchestrator",
            },
            "createdAtMs": 1_700_000_000_000,
            "updatedAtMs": 1_700_000_000_000,
            "workspaceId": workspace_id,
        },
        "capacity": {
            "teamsUsed": len(teams),
            "teamsLimit": 4,
            "agentsUsed": 1 + 2 * len(teams),
            "agentsLimit": 20,
            "teamMembersLimit": 8,
        },
        "teams": teams,
    }


def test_org_controls_fail_closed_on_run_list_and_partial_abort_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run-list and later abort failures must block schedule pause and team deletion."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    organization_workspace_id: str | None = None
    run_list_unavailable = True
    abort_error = False
    aborted_runs: list[str] = []
    abort_requests: list[str] = []
    run_list_requests: list[str] = []
    delete_requests: list[str] = []

    def unexpected_schedule_pause() -> int:
        """Fail if stop reaches its local schedule mutation after an upstream failure."""
        pytest.fail("schedule pause must wait for every open DAG run to abort")

    monkeypatch.setattr(
        "app.console.application.organization.console_org_control_app.now_epoch_ms",
        unexpected_schedule_pause,
    )

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == f"/internal/v1/organizations/{_ORG_ID}/ledger":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_ledger_wire(workspace_id=organization_workspace_id),
            )
        if request.method == "GET" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs":
            run_list_requests.append(path)
            if run_list_unavailable:
                return httpx.Response(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    json={
                        "code": "ORCHESTRATION_TEST_UNAVAILABLE",
                        "message": "Injected run-list failure",
                        "retryable": True,
                    },
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "runs": [
                        _dag_run_wire(
                            dag_run_id=_DAG_RUN_ACTIVE_A,
                            state="ABORTED" if _DAG_RUN_ACTIVE_A in aborted_runs else "ACTIVE",
                            team_id=_TEAM_A_ID,
                            title="First team run",
                        ),
                        _dag_run_wire(
                            dag_run_id=_DAG_RUN_ACTIVE_B,
                            state="HUMAN_REVIEW",
                            team_id=_TEAM_A_ID,
                            title="Second team run",
                        ),
                    ]
                },
            )
        if request.method == "POST" and path.endswith("/abort"):
            run_id = path.split("/")[-2]
            abort_requests.append(run_id)
            if run_id == _DAG_RUN_ACTIVE_B:
                if abort_error:
                    return httpx.Response(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        json={
                            "code": "ORCHESTRATION_TEST_UNAVAILABLE",
                            "message": "Injected abort failure",
                            "retryable": True,
                        },
                    )
                return httpx.Response(
                    status.HTTP_200_OK,
                    json=_dag_run_wire(
                        dag_run_id=run_id,
                        state="HUMAN_REVIEW",
                        team_id=_TEAM_A_ID,
                        title="Run remains open",
                    ),
                )
            aborted_runs.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json=_dag_run_wire(
                    dag_run_id=run_id,
                    state="ABORTED",
                    team_id=_TEAM_A_ID,
                    title="Aborted team run",
                ),
            )
        if request.method == "POST" and path == (
            f"/internal/v1/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/delete"
        ):
            delete_requests.append(path)
            return httpx.Response(status.HTTP_200_OK, json={})
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"Unhandled {path}"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        missing_workspace = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": True},
        )
        assert missing_workspace.status_code == status.HTTP_502_BAD_GATEWAY
        assert missing_workspace.json()["code"] == "orchestration_invalid_payload"
        assert run_list_requests == []
        assert abort_requests == []

        organization_workspace_id = _WORKSPACE_ID
        list_failure = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": True},
        )
        assert list_failure.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert list_failure.json()["code"] == "ORCHESTRATION_TEST_UNAVAILABLE"
        assert run_list_requests == [f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs"]
        assert abort_requests == []

        run_list_unavailable = False
        partial_abort_failure = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": True},
        )
        assert partial_abort_failure.status_code == status.HTTP_502_BAD_GATEWAY
        assert partial_abort_failure.json()["code"] == "orchestration_invalid_payload"
        assert abort_requests == [_DAG_RUN_ACTIVE_A, _DAG_RUN_ACTIVE_B]
        assert aborted_runs == [_DAG_RUN_ACTIVE_A]

        abort_error = True
        is_error, delete_error = call_mcp_tool(
            client,
            name="heterarchy_delete_organization_team",
            arguments={
                "organization_id": _ORG_ID,
                "team_id": _TEAM_A_ID,
                "expected_team_revision": 1,
                "request_id": "00000000-0000-7000-8000-000000000744",
            },
        )
        assert is_error, delete_error
        assert "ORCHESTRATION_TEST_UNAVAILABLE" in delete_error
        assert abort_requests == [_DAG_RUN_ACTIVE_A, _DAG_RUN_ACTIVE_B, _DAG_RUN_ACTIVE_B]
        assert delete_requests == []


def test_org_stop_conflict_reads_back_once_without_reporting_a_prior_abort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A terminal 409 readback is safe but is not a newly aborted run."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    abort_requests: list[str] = []
    readback_requests: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == f"/internal/v1/organizations/{_ORG_ID}/ledger":
            return httpx.Response(status.HTTP_200_OK, json=_ledger_wire())
        if request.method == "GET" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "runs": [
                        _dag_run_wire(
                            dag_run_id=_DAG_RUN_ACTIVE_A,
                            state="ACTIVE",
                            team_id=_TEAM_A_ID,
                            title="Team run",
                        )
                    ]
                },
            )
        if request.method == "POST" and path.endswith("/abort"):
            abort_requests.append(path.split("/")[-2])
            return httpx.Response(
                status.HTTP_409_CONFLICT,
                json={
                    "code": "DAG_RUN_ABORT_CONFLICT",
                    "message": "Run was already stopped",
                    "retryable": False,
                },
            )
        if request.method == "GET" and path == (
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ACTIVE_A}"
        ):
            readback_requests.append(path)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run": _dag_run_wire(
                        dag_run_id=_DAG_RUN_ACTIVE_A,
                        state="ABORTED",
                        team_id=_TEAM_A_ID,
                        title="Previously aborted team run",
                    ),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"Unhandled {path}"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        response = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": False},
        )

    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json()["aborted_dag_run_ids"] == []
    assert abort_requests == [_DAG_RUN_ACTIVE_A]
    assert readback_requests == [f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{_DAG_RUN_ACTIVE_A}"]


def test_team_delete_passes_unreviewed_runs_and_a_repeat_cleans_up_after_a_lost_reply(
    tmp_path: Path,
) -> None:
    """Stop spares a CANDIDATE_READY run, delete aborts each one, and a repeat ends the job."""
    builder = ScheduledTestBuilder(root=tmp_path)
    newest_run, old_run = _DAG_RUN_ACTIVE_A, _DAG_RUN_ACTIVE_B
    aborted: list[str] = []
    is_deleted = [False]
    delete_path = f"/internal/v1/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/delete"

    def run_wire(run_id: str) -> JsonObject:
        state = "ABORTED" if run_id in aborted else "CANDIDATE_READY"
        return _dag_run_wire(dag_run_id=run_id, state=state, team_id=_TEAM_A_ID, title="Result")

    def refusal(status_code: int, code: str) -> httpx.Response:
        return httpx.Response(status_code, json={"code": code, "message": code, "retryable": False})

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/internal/v1/organizations/{_ORG_ID}/ledger":
            return httpx.Response(200, json=_ledger_wire(include_teams=not is_deleted[0]))
        if path.endswith("/ledger"):
            return refusal(404, "ORGANIZATION_NOT_FOUND")
        if path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs":
            # A full page: the Team's older run is no longer on it.
            others = [
                _dag_run_wire(
                    dag_run_id=str(uuid4()), state="SETTLED", team_id=_TEAM_B_ID, title="Other"
                )
                for _ in range(127)
            ]
            return httpx.Response(200, json={"runs": [run_wire(newest_run), *others]})
        if path == f"/internal/v1/workspaces/{_WORKSPACE_ID}/situation-board":
            items = [
                {
                    "itemId": f"dag-run:{run_id}",
                    "kind": "DAG_RUN",
                    "bucket": "READY_FOR_REVIEW",
                    "waitReason": "OWNER_SETTLEMENT",
                    "title": "Result",
                    "stateLabel": "CANDIDATE_READY",
                    "statusDetail": None,
                    "teamId": _TEAM_A_ID,
                    "teamName": "7H 전술 알파 원팀",
                    "organizationId": _ORG_ID,
                    "subjectId": run_id,
                    "artifactHint": None,
                    "startedAtMs": 1_700_000_001_000,
                    "waitingOwnerSinceMs": 1_700_000_002_000,
                    "lastActivityAtMs": 1_700_000_002_000,
                    "nextDeadlineAtMs": None,
                    "drillDown": {
                        "target": "DAG_RUN",
                        "dagRunId": run_id,
                        "organizationId": None,
                        "teamId": None,
                        "decisionId": None,
                        "missionId": None,
                        "discussionSessionId": None,
                        "scheduleId": None,
                    },
                }
                for run_id in (newest_run, old_run)
            ]
            return httpx.Response(
                200,
                json={
                    "workspaceId": _WORKSPACE_ID,
                    "organizationId": _ORG_ID,
                    "organizationName": "sky-quant-firm",
                    "generatedAtMs": 1_700_000_003_000,
                    "counts": {
                        "needsOwner": 0,
                        "readyForReview": 2,
                        "inProgress": 0,
                        "blocked": 0,
                        "completed": 0,
                    },
                    "items": items,
                    "upcoming": [],
                },
            )
        if request.method == "GET" and path.endswith(old_run):
            return httpx.Response(
                200,
                json={
                    "run": run_wire(old_run),
                    "members": [],
                    "verdicts": [],
                    "acceptanceCriteria": [],
                },
            )
        if path.endswith("/abort"):
            aborted.append(path.split("/")[-2])
            return httpx.Response(200, json=run_wire(aborted[-1]))
        if path == delete_path:
            if is_deleted[0]:
                return refusal(404, "NOT_FOUND")
            if set(aborted) != {newest_run, old_run}:
                return refusal(409, "TEAM_BUSY")
            is_deleted[0] = True
            raise httpx.ReadTimeout("reply lost", request=request)
        return refusal(404, "NOT_FOUND")

    async def bind_schedules(owners: list[tuple[str, str]]) -> None:
        database = builder.database()
        try:
            async with database.create_session() as session:
                ids = list(await session.scalars(select(ScheduleORM.schedule_id)))
                for schedule_id, (organization_id, team_id) in zip(ids, owners, strict=True):
                    await session.execute(
                        update(ScheduleORM)
                        .where(ScheduleORM.schedule_id == schedule_id)
                        .values(organization_id=organization_id, team_id=team_id)
                    )
                await session.commit()
        finally:
            await database.dispose()

    async def stored_owners() -> set[tuple[str | None, str | None]]:
        database = builder.database()
        try:
            async with database.create_session() as session:
                rows = await session.execute(
                    select(ScheduleORM.organization_id, ScheduleORM.team_id)
                )
                return {(organization_id, team_id) for organization_id, team_id in rows}
        finally:
            await database.dispose()

    other_org_id = str(uuid4())
    target = (_ORG_ID, _TEAM_A_ID)
    kept = {(_ORG_ID, _TEAM_B_ID), (other_org_id, _TEAM_A_ID)}
    body = {"requestId": str(uuid4()), "expectedTeamRevision": 1}
    team_url = f"/orchestrations/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}"
    with (
        GatewayTestClientBuilder()
        .with_database_url(value=builder.database_url)
        .with_handler(handle)
        .build_client() as client
    ):
        for index in range(3):
            created = client.post(
                "/diagnostics/console/schedules",
                json=builder.request(due_ms=now_epoch_ms() + 86_400_000, thread_id=f"t-{index}"),
            )
            assert created.status_code == status.HTTP_200_OK, created.text
        asyncio.run(bind_schedules([target, *kept]))

        stopped = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": False},
        )
        assert stopped.json()["aborted_dag_run_ids"] == []

        lost = client.post(f"{team_url}/delete", json=body)
        assert lost.status_code >= 500, lost.text
        assert is_deleted[0]
        assert asyncio.run(stored_owners()) == {target, *kept}

        unknown = client.post(
            f"/orchestrations/organizations/{other_org_id}/teams/{_TEAM_A_ID}/delete", json=body
        )
        assert unknown.status_code == status.HTTP_404_NOT_FOUND
        assert asyncio.run(stored_owners()) == {target, *kept}

        repeated = client.post(f"{team_url}/delete", json=body)
        assert repeated.status_code == status.HTTP_200_OK, repeated.text
        assert repeated.json() == {
            "organizationId": _ORG_ID,
            "teamId": _TEAM_A_ID,
            "deleted": True,
        }
        assert asyncio.run(stored_owners()) == kept


def test_org_stop_cascade_delete_ceo_room_and_org_presets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify team/org stop (REST+MCP), cascade team delete, CEO room, and org presets apply."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_MCP_REQUIRE_OAUTH", raising=False)
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    aborted_runs: list[str] = []
    deleted_dag_runs: list[str] = []
    deleted_collabs: list[str] = []
    deleted_orgs: list[str] = []
    created_orgs: list[str] = []
    deleted_teams: list[str] = []
    updated_profiles: list[str] = []
    created_teams: list[JsonObject] = []
    newest_page = [
        _profile_wire(
            profile_id=f"00000000-0000-7000-8000-0000000008{index:02x}",
            request_id=f"00000000-0000-7000-8999-0000000008{index:02x}",
            display_name="무관한 프로필",
            cli_engine="codex",
            model_id="gpt-unrelated",
            effort="high",
            persona_skill_id=None,
        )
        for index in range(64)
    ]
    runner_requests: list[JsonObject] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = decode_json(request.content) if request.content else None
        if request.method == "POST" and path == "/v1/runs":
            assert isinstance(body, dict)
            runner_requests.append(body)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": str(body["run_id"]),
                    "execution_status": "completed",
                    "reply": "현재 원팀은 NO_TRADE 상태로 현금을 안전하게 보존 중입니다.",
                    "latency_ms": 420,
                    "events": [],
                    "mcp_receipt": {
                        "servers": [
                            {
                                "server_id": "sky-backcraft",
                                "transport": "streamable_http",
                                "access_class": "write_capable",
                                "read_only_tools": False,
                                "bridged": False,
                                "warm_running": False,
                                "initialized": True,
                                "tools_count": 12,
                                "last_error": None,
                                "tool_calls_ok": 1,
                                "tool_calls_failed": 0,
                                "tools_called": ["live_status"],
                            }
                        ]
                    },
                },
            )
        if request.method == "POST" and path == "/v1/runs/stream":
            assert isinstance(body, dict)
            runner_requests.append(body)
            run_id_str = str(body["run_id"])
            started_json = json.dumps(
                {
                    "run_id": run_id_str,
                    "provider": "claude",
                    "model_id": "claude-fable-5-2",
                    "effect": "high",
                    "workspace_bound": False,
                    "web_search_enabled": False,
                    "mounted_mcp_servers": [
                        {
                            "server_id": "sky-backcraft",
                            "transport": "streamable_http",
                            "access_class": "write_capable",
                            "read_only_tools": False,
                            "bridged": False,
                            "warm_running": False,
                            "initialized": True,
                            "tools_count": 12,
                            "last_error": None,
                        }
                    ],
                }
            )
            mcp_event_json = json.dumps(
                {
                    "sequence": 1,
                    "event_type": "mcp_bridge",
                    "item_type": "mcp__sky-backcraft__live_status",
                    "status": "ok",
                    "action_kind": "tool",
                    "action_label": "MCP 도구 호출 완료",
                    "detail": "live_status ok",
                    "reasoning_summary": None,
                    "text_preview": None,
                }
            )
            final_json = json.dumps(
                {
                    "run_id": run_id_str,
                    "execution_status": "completed",
                    "reply": "스트리밍 보고: sky-backcraft LIVE 상태 정상입니다.",
                    "latency_ms": 310,
                    "events": [],
                    "mcp_receipt": {
                        "servers": [
                            {
                                "server_id": "sky-backcraft",
                                "transport": "streamable_http",
                                "access_class": "write_capable",
                                "read_only_tools": False,
                                "bridged": False,
                                "warm_running": False,
                                "initialized": True,
                                "tools_count": 12,
                                "last_error": None,
                                "tool_calls_ok": 1,
                                "tool_calls_failed": 0,
                                "tools_called": ["live_status"],
                            }
                        ]
                    },
                }
            )
            sse_body = (
                f"event: started\ndata: {started_json}\n\n"
                ": keepalive\n\n"
                f"event: cli_event\ndata: {mcp_event_json}\n\n"
                f"event: final\ndata: {final_json}\n\n"
            )
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                content=sse_body.encode("utf-8"),
            )
        if request.method == "PUT" and path == "/v1/cli/config":
            return httpx.Response(status.HTTP_200_OK, json=body if isinstance(body, dict) else {})
        if request.method == "GET" and path == f"/internal/v1/organizations/{_ORG_ID}/ledger":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_ledger_wire(include_teams=_TEAM_A_ID not in deleted_teams),
            )
        if (
            request.method == "GET"
            and path == f"/internal/v1/workspaces/{_WORKSPACE_ID}/organizations"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _WORKSPACE_ID,
                    "organizations": [
                        {
                            "organization": _ledger_wire()["organization"],
                            "activity": {
                                "runningRuns": 1,
                                "openMissions": 0,
                                "openGovernance": 0,
                                "dispatchedTurns": 0,
                            },
                            "latestWorkTitle": "1시간 실거래 복기",
                            "hasActiveWork": True,
                            "activeTeamCount": 2,
                            "totalMemberCount": 3,
                        }
                    ],
                },
            )
        if request.method == "GET" and path == f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs":
            runs = [
                _dag_run_wire(
                    dag_run_id=_DAG_RUN_ACTIVE_A,
                    state="ABORTED" if _DAG_RUN_ACTIVE_A in aborted_runs else "ACTIVE",
                    team_id=_TEAM_A_ID,
                    title="Team A live run",
                ),
                _dag_run_wire(
                    dag_run_id=_DAG_RUN_ACTIVE_B,
                    state="ABORTED" if _DAG_RUN_ACTIVE_B in aborted_runs else "HUMAN_REVIEW",
                    team_id=_TEAM_B_ID,
                    title="Team B review run",
                ),
                _dag_run_wire(
                    dag_run_id=_DAG_RUN_SETTLED_A,
                    state="SETTLED",
                    team_id=_TEAM_A_ID,
                    title="Team A settled run",
                ),
            ]
            return httpx.Response(status.HTTP_200_OK, json={"runs": runs})
        if request.method == "POST" and path.endswith("/abort"):
            run_id = path.split("/")[-2]
            aborted_runs.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json=_dag_run_wire(
                    dag_run_id=run_id,
                    state="ABORTED",
                    team_id=_TEAM_A_ID if run_id == _DAG_RUN_ACTIVE_A else _TEAM_B_ID,
                    title="Aborted run",
                ),
            )
        if request.method == "DELETE" and path.startswith(
            f"/v1/workspaces/{_WORKSPACE_ID}/dag-runs/"
        ):
            run_id = path.rsplit("/", 1)[-1]
            deleted_dag_runs.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _WORKSPACE_ID, "dagRunId": run_id, "deleted": True},
            )
        if (
            request.method == "DELETE"
            and path == f"/v1/organizations/{_ORG_ID}/collaborations/{_COLLAB_ID}"
        ):
            deleted_collabs.append(_COLLAB_ID)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organizationId": _ORG_ID,
                    "collabSessionId": _COLLAB_ID,
                    "deleted": True,
                    "deletedDagRunIds": [_DAG_RUN_SETTLED_A],
                },
            )
        if request.method == "DELETE" and path == f"/internal/v1/organizations/{_ORG_ID}":
            deleted_orgs.append(_ORG_ID)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organizationId": _ORG_ID,
                    "deleted": True,
                    "deletedDagRunIds": [_DAG_RUN_ACTIVE_B],
                    "deletedTeamIds": [_TEAM_B_ID],
                },
            )
        if request.method == "POST" and path == "/internal/v1/organizations/create":
            assert isinstance(body, dict)
            new_org_id = str(body["organizationId"])
            created_orgs.append(new_org_id)
            base_org = _ledger_wire()["organization"]
            assert isinstance(base_org, dict)
            base_orch = base_org["orchestrator"]
            assert isinstance(base_orch, dict)
            new_org = {
                **base_org,
                "organizationId": new_org_id,
                "displayName": str(body["displayName"]),
                "purpose": str(body["purpose"]),
                "orchestrator": {
                    **base_orch,
                    "profileId": str(body["orchestratorProfileId"]),
                },
            }
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={"organization": new_org, "replayed": False},
            )
        if (
            request.method == "POST"
            and path.startswith("/internal/v1/organizations/")
            and path.endswith("/teams/create")
        ):
            assert isinstance(body, dict)
            created_teams.append(body)
            raw_max_members = body["maxMembers"]
            if not isinstance(raw_max_members, int) or isinstance(raw_max_members, bool):
                raise AssertionError("Expected an integer maxMembers request field")
            target_org_id = path.split("/")[4]
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "team": _team_entry_wire(
                        team_id=str(body["teamId"]),
                        name=str(body["name"]),
                        purpose=str(body["purpose"]),
                        max_members=raw_max_members,
                        organization_id=target_org_id,
                    ),
                    "capacity": {
                        "teamsUsed": 1,
                        "teamsLimit": 4,
                        "agentsUsed": 3,
                        "agentsLimit": 20,
                        "teamMembersLimit": 8,
                    },
                    "replayed": False,
                },
            )
        if (
            request.method == "POST"
            and path == f"/internal/v1/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/delete"
        ):
            deleted_teams.append(_TEAM_A_ID)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "team": _team_entry_wire(
                        team_id=_TEAM_A_ID, name="7H 전술 알파 원팀", purpose="단기 알파"
                    ),
                    "capacity": {
                        "teamsUsed": 0,
                        "teamsLimit": 4,
                        "agentsUsed": 1,
                        "agentsLimit": 20,
                        "teamMembersLimit": 8,
                    },
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/internal/v1/agent-profiles/{_CEO_PROFILE_ID}":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_profile_wire(
                    profile_id=_CEO_PROFILE_ID,
                    display_name="Team-Orchestrator",
                    cli_engine="claude",
                    model_id="claude-fable-5-2",
                    effort="high",
                    persona_skill_id="persona-quant-ceo",
                    request_id="00000000-0000-7000-8999-000000000731",
                ),
            )
        if request.method == "POST" and path == "/internal/v1/agent-profiles":
            assert isinstance(body, dict)
            exec_pref = body.get("executionPreference")
            assert isinstance(exec_pref, dict)
            new_profile_id = str(uuid4())
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "profile": _profile_wire(
                        profile_id=new_profile_id,
                        display_name=str(body["displayName"]),
                        cli_engine=str(exec_pref["cliEngine"]),
                        model_id=str(body["preferredModel"]),
                        effort=str(body["preferredReasoning"]),
                        persona_skill_id=(
                            str(body["personaSkillId"])
                            if body.get("personaSkillId") is not None
                            else None
                        ),
                        request_id=str(body["requestId"]),
                        revision=1,
                    ),
                    "created": True,
                },
            )
        if request.method == "GET" and path == "/internal/v1/agent-profiles":
            # The members are older than a full first page of profiles that match no seat.
            if request.url.params.get("after") != newest_page[-1]["profileId"]:
                return httpx.Response(status.HTTP_200_OK, json=newest_page)
            return httpx.Response(
                status.HTTP_200_OK,
                json=[
                    _profile_wire(
                        profile_id=_MEMBER_1_ID,
                        request_id="00000000-0000-7000-8999-000000000732",
                        display_name="스카우트",
                        cli_engine="claude",
                        model_id="claude-haiku-5-5",
                        effort="low",
                        persona_skill_id="persona-micro-economist",
                    ),
                    _profile_wire(
                        profile_id=_MEMBER_2_ID,
                        request_id="00000000-0000-7000-8999-000000000733",
                        display_name="설계자",
                        cli_engine="agy",
                        model_id="gemini-4-neon",
                        effort="high",
                        persona_skill_id="persona-strategy-architect",
                    ),
                ],
            )
        if (
            request.method == "PUT"
            and path == f"/internal/v1/agent-profiles/{_CEO_PROFILE_ID}/configuration"
        ):
            assert isinstance(body, dict)
            updated_profiles.append(_CEO_PROFILE_ID)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "requestId": str(body["requestId"]),
                    "expectedRevision": 1,
                    "kind": "update",
                    "profile": _profile_wire(
                        profile_id=_CEO_PROFILE_ID,
                        display_name="Team-Orchestrator",
                        cli_engine="claude",
                        model_id="claude-fable-5-2",
                        effort="high",
                        persona_skill_id="persona-quant-ceo",
                        request_id=str(body["requestId"]),
                        revision=2,
                    ),
                    "replayed": False,
                },
            )
        if request.method == "GET" and path == f"/v1/organizations/{_ORG_ID}/collaborations":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessions": [
                        {
                            "collabSessionId": _COLLAB_ID,
                            "organizationId": _ORG_ID,
                            "workspaceId": _WORKSPACE_ID,
                            "requestId": "00000000-0000-7000-8000-000000000799",
                            "title": "1시간 실거래 복기",
                            "prompt": "실거래 점검",
                            "selectionMode": "EXPLICIT_TEAMS",
                            "selectedTeamIds": [_TEAM_A_ID],
                            "ceoFullDelegation": True,
                            "maxPeerRejectionRounds": 2,
                            "peerRejectionCount": 0,
                            "state": "SETTLED",
                            "humanReviewReason": None,
                            "ownerInboxItemId": None,
                            "createdAtMs": 1_700_000_005_000,
                            "updatedAtMs": 1_700_000_006_000,
                        }
                    ]
                },
            )
        if (
            request.method == "GET"
            and path == f"/v1/organizations/{_ORG_ID}/collaborations/{_COLLAB_ID}"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "session": {
                        "collabSessionId": _COLLAB_ID,
                        "organizationId": _ORG_ID,
                        "workspaceId": _WORKSPACE_ID,
                        "requestId": "00000000-0000-7000-8000-000000000799",
                        "title": "1시간 실거래 복기",
                        "prompt": "실거래 점검",
                        "selectionMode": "EXPLICIT_TEAMS",
                        "selectedTeamIds": [_TEAM_A_ID],
                        "ceoFullDelegation": True,
                        "maxPeerRejectionRounds": 2,
                        "peerRejectionCount": 0,
                        "state": "SETTLED",
                        "humanReviewReason": None,
                        "ownerInboxItemId": None,
                        "createdAtMs": 1_700_000_005_000,
                        "updatedAtMs": 1_700_000_006_000,
                    },
                    "teamRuns": [],
                    "packets": [
                        {
                            "packetId": _PACKET_ID,
                            "collabSessionId": _COLLAB_ID,
                            "seq": 2,
                            "packetKind": "EXECUTIVE_REPORT",
                            "sourceDagRunId": _DAG_RUN_SETTLED_A,
                            "fromUnitKind": "TEAM",
                            "fromTeamId": _TEAM_A_ID,
                            "fromDisplayName": "7H 전술 알파 원팀",
                            "toUnitKind": "ORCHESTRATOR",
                            "toTeamId": None,
                            "toDisplayName": "Team-Orchestrator",
                            "summary": "NO_TRADE — 현금 100,002 KRW 보존",
                            "bodyMarkdown": "## 요약\n스프레드 조건 미달로 NO_TRADE 유지",
                            "decisionRequest": None,
                            "riskAndStatus": "리스크 정상",
                            "acceptanceCriteria": [],
                            "worktreeSnapshotOid": None,
                            "createdAtMs": 1_700_000_006_000,
                        }
                    ],
                    "delegatedReceipts": [],
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"Unhandled {path}"})

    with (
        GatewayTestClientBuilder()
        .with_handler(handle)
        .with_runner_config_handler(handle)
        .build_client() as client
    ):
        # 1. Team-level stop (REST)
        outside_team_resp = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_OUTSIDE_ORG_ID}/stop",
            json={"pause_schedules": False},
        )
        assert outside_team_resp.status_code == status.HTTP_404_NOT_FOUND
        stop_team_resp = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/teams/{_TEAM_A_ID}/stop",
            json={"pause_schedules": False},
        )
        assert stop_team_resp.status_code == status.HTTP_200_OK, stop_team_resp.text
        assert stop_team_resp.json()["aborted_dag_run_ids"] == [_DAG_RUN_ACTIVE_A]

        # 2. Organization-wide stop via MCP
        is_err, raw_stop = call_mcp_tool(
            client,
            name="heterarchy_stop_organization",
            arguments={"organization_id": _ORG_ID, "pause_schedules": True},
        )
        assert not is_err, raw_stop
        stop_org_data = json.loads(raw_stop)
        assert stop_org_data["aborted_dag_run_ids"] == [_DAG_RUN_ACTIVE_B]

        # Register workspace-scoped write_capable HTTPS MCP server to verify RC-3 CEO mount.
        reg_mcp = client.put(
            "/diagnostics/console/mcp-registry/sky-backcraft",
            json={
                "serverId": "sky-backcraft",
                "displayName": "Sky Backcraft Live",
                "transport": "streamable_http",
                "url": "https://skybackcraft.store/mcp",
                "accessClass": "write_capable",
                "scope": "workspace",
                "workspaceIds": [_WORKSPACE_ID],
                "enabled": True,
            },
        )
        assert reg_mcp.status_code == status.HTTP_200_OK, reg_mcp.text

        # 3. CEO Room GET + POST + STREAM + DELETE
        room_get = client.get(f"/diagnostics/console/organizations/{_ORG_ID}/ceo-room")
        assert room_get.status_code == status.HTTP_200_OK, room_get.text
        room_data = room_get.json()
        assert room_data["reports"][0]["kind"] == "EXECUTIVE_REPORT"

        room_post = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/ceo-room/messages",
            json={"workspace_id": _WORKSPACE_ID, "content": "현재 원팀 상황 보고해 줘"},
        )
        assert room_post.status_code == status.HTTP_200_OK, room_post.text
        posted = room_post.json()
        assert len(posted["messages"]) == 2
        assert posted["messages"][1]["role"] == "assistant"
        assert "NO_TRADE" in posted["messages"][1]["content"]
        assert posted["messages"][1]["mcp_receipt"]["servers"][0]["server_id"] == "sky-backcraft"
        assert runner_requests[0]["approval_mode"] == "workspace-write"
        assert runner_requests[0]["mcp_mount_policy"] == {
            "server_ids": ["sky-backcraft"],
            "require_read_only_mcp": False,
        }
        assert "sky-backcraft" in str(runner_requests[0]["prompt"])
        assert runner_requests[0]["model_id"] == "claude-fable-5-2"

        stream_post = client.post(
            f"/diagnostics/console/organizations/{_ORG_ID}/ceo-room/messages/stream",
            json={"workspace_id": _WORKSPACE_ID, "content": "스트리밍으로 실시간 상태 알려줘"},
        )
        assert stream_post.status_code == status.HTTP_200_OK, stream_post.text
        assert "event: started" in stream_post.text
        assert "event: cli_event" in stream_post.text
        assert "mcp__sky-backcraft__live_status" in stream_post.text
        assert "event: final" in stream_post.text
        assert "스트리밍 보고: sky-backcraft LIVE 상태 정상입니다." in stream_post.text

        room_after_stream = client.get(f"/diagnostics/console/organizations/{_ORG_ID}/ceo-room")
        assert room_after_stream.status_code == status.HTTP_200_OK
        after_msgs = room_after_stream.json()["messages"]
        assert len(after_msgs) == 4
        assert after_msgs[3]["mcp_receipt"]["servers"][0]["tools_called"] == ["live_status"]

        room_clear = client.delete(
            f"/diagnostics/console/organizations/{_ORG_ID}/ceo-room/messages"
        )
        assert room_clear.status_code == status.HTTP_200_OK
        assert room_clear.json()["cleared_count"] == 4

        # 4. Organization Presets CRUD + Apply (replaces existing team via cascade delete!)
        upsert = client.post(
            "/diagnostics/console/organization-presets",
            json={
                "preset_id": "test-quant-org",
                "display_name": "테스트 퀀트 조직",
                "description": "원팀 프리셋",
                "organization_purpose": "단기 알파 운용",
                "orchestrator": {
                    "display_name": "Team-Orchestrator",
                    "role_label": "CEO",
                    "cli_engine": "claude",
                    "model_id": "claude-fable-5-2",
                    "reasoning_effort": "high",
                    "persona_skill_id": "persona-quant-ceo",
                    "base_capabilities": ["quant"],
                },
                "teams": [
                    {
                        "team_name": "7H 전술 알파 원팀",
                        "purpose": "단기 알파",
                        "members": [
                            {
                                "display_name": "스카우트",
                                "role_label": "분석",
                                "cli_engine": "claude",
                                "model_id": "claude-haiku-5-5",
                                "reasoning_effort": "low",
                                "persona_skill_id": "persona-micro-economist",
                                "base_capabilities": ["quant"],
                            },
                            {
                                "display_name": "설계자",
                                "role_label": "전략",
                                "cli_engine": "agy",
                                "model_id": "gemini-4-neon",
                                "reasoning_effort": "high",
                                "persona_skill_id": "persona-strategy-architect",
                                "base_capabilities": ["quant"],
                            },
                        ],
                    }
                ],
            },
        )
        assert upsert.status_code == status.HTTP_200_OK, upsert.text

        # Seed DAG metadata before preset apply so we can verify genuine SQL hard-delete
        for seed_id in (_DAG_RUN_ACTIVE_A, f"dag-run-{_DAG_RUN_ACTIVE_A}", _DAG_RUN_SETTLED_A):
            seed_meta = client.post(
                "/diagnostics/console/item-metadata",
                json={"item_kind": "dag", "item_id": seed_id, "custom_title": "Seed DAG"},
            )
            assert seed_meta.status_code == status.HTTP_200_OK

        applied = client.post(
            "/diagnostics/console/organization-presets/test-quant-org/apply",
            json={
                "workspace_id": _WORKSPACE_ID,
                "replace_existing_teams": True,
                "reuse_idle_profiles": True,
            },
        )
        assert applied.status_code == status.HTTP_200_OK, applied.text
        apply_data = applied.json()
        assert apply_data["organization_id"] == _ORG_ID
        assert apply_data["orchestrator_profile_id"] == _CEO_PROFILE_ID
        assert _CEO_PROFILE_ID in updated_profiles
        assert _TEAM_A_ID in deleted_teams
        assert _DAG_RUN_ACTIVE_A in deleted_dag_runs
        assert len(apply_data["created_team_ids"]) == 1
        assert len(created_teams) == 1
        seated = created_teams[0]["members"]
        assert isinstance(seated, list)
        assert [seat["profileId"] for seat in seated if isinstance(seat, dict)] == [
            _MEMBER_1_ID,
            _MEMBER_2_ID,
        ]

        # Verify cascade-deleted DAG runs were genuinely hard-deleted from console_item_metadata
        meta_resp = client.get("/diagnostics/console/item-metadata")
        assert meta_resp.status_code == status.HTTP_200_OK
        remaining_dag_keys = {
            item["item_id"] for item in meta_resp.json()["items"] if item["item_kind"] == "dag"
        }
        assert _DAG_RUN_ACTIVE_A not in remaining_dag_keys
        assert f"dag-run-{_DAG_RUN_ACTIVE_A}" not in remaining_dag_keys

        # 5. Apply preset with create_new=True creates a second org alongside existing ones
        applied_new = client.post(
            "/diagnostics/console/organization-presets/test-quant-org/apply",
            json={
                "workspace_id": _WORKSPACE_ID,
                "create_new": True,
                "reuse_idle_profiles": True,
            },
        )
        assert applied_new.status_code == status.HTTP_200_OK, applied_new.text
        assert applied_new.json()["organization_id"] != _ORG_ID
        assert applied_new.json()["organization_id"] in created_orgs

        # 6. Collab session hard-delete cleans Console metadata for returned deletedDagRunIds
        collab_del = client.delete(
            f"/orchestrations/organizations/{_ORG_ID}/collaborations/{_COLLAB_ID}"
        )
        assert collab_del.status_code == status.HTTP_200_OK, collab_del.text
        assert collab_del.json()["deletedDagRunIds"] == [_DAG_RUN_SETTLED_A]
        assert deleted_collabs == [_COLLAB_ID]
        meta_after_collab = client.get("/diagnostics/console/item-metadata").json()["items"]
        assert all(item["item_id"] != _DAG_RUN_SETTLED_A for item in meta_after_collab)

        # 7. Organization hard-delete cleans org metadata & CEO messages while preserving presets
        org_meta_seed = client.post(
            "/diagnostics/console/item-metadata",
            json={"item_kind": "organization", "item_id": _ORG_ID, "custom_title": "Org Title"},
        )
        assert org_meta_seed.status_code == status.HTTP_200_OK
        org_del = client.delete(f"/diagnostics/console/organizations/{_ORG_ID}")
        assert org_del.status_code == status.HTTP_200_OK, org_del.text
        org_del_data = org_del.json()
        assert org_del_data["deleted_dag_run_ids"] == [_DAG_RUN_ACTIVE_B]
        assert org_del_data["deleted_team_ids"] == [_TEAM_B_ID]
        assert deleted_orgs == [_ORG_ID]
        meta_after_org = client.get("/diagnostics/console/item-metadata").json()["items"]
        assert all(item["item_id"] != _ORG_ID for item in meta_after_org)
        # Presets strictly survive organization deletion
        presets_after = client.get("/diagnostics/console/organization-presets")
        assert presets_after.status_code == status.HTTP_200_OK
        assert [p["preset_id"] for p in presets_after.json()["presets"]] == ["test-quant-org"]

        # Delete preset
        del_resp = client.delete("/diagnostics/console/organization-presets/test-quant-org")
        assert del_resp.status_code == status.HTTP_200_OK
        assert del_resp.json()["presets"] == []
