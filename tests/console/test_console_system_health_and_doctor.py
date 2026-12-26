"""Contract tests for S5 degraded-mode subsystem health isolation and 1-click Doctor playbooks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import status

from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.utils.notification_key_utils import local_notification_recipient_id
from app.console.utils.time_utils import now_epoch_ms
from app.shared.types.base_types import JsonObject
from tests.shared.console_test_helpers import forge_failure_reply
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema
from tests.shared.resp_test_server import running_resp_server as _running_resp_server

_SYSTEM_HEALTH_PATH = "/diagnostics/console/system-health"
_DOCTOR_RUN_PATH = "/diagnostics/console/doctor/run"
_PROJECT_ISO_ID = "00000000-0000-0000-0000-0000000000a1"
_PROJECT_CG_ID = "00000000-0000-0000-0000-0000000000a2"


@dataclass
class _SystemHealthMockState:
    """Mutable upstream responses for isolated Core-vs-Auxiliary health tests."""

    forge_ready: bool = True
    forge_offline: bool = False
    forge_unavailable: bool = False
    orch_ready: bool = True
    runner_alive: bool = True
    alexandria_strategy: str = "HYBRID"
    alexandria_embedding: str = "HEALTHY"
    alexandria_vector: str = "HEALTHY"
    alexandria_offline: bool = False


def _make_health_handler(*, state: _SystemHealthMockState) -> httpx.MockTransport:
    """Build deterministic mock transport routing Forge, Orchestration, Alexandria, and Runner."""

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if state.forge_unavailable and path.startswith("/api/v1/commands/"):
            return forge_failure_reply(
                failure=(status.HTTP_409_CONFLICT, "FORGE_UNAVAILABLE"),
                request_id=json.loads(request.content)["request_id"],
            )
        if request.method == "GET" and path == "/readyz":
            if state.forge_offline:
                raise httpx.ConnectError("forge down", request=request)
            if state.forge_ready:
                return httpx.Response(status.HTTP_200_OK, json={"ready": True})
            return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"ready": False})
        if request.method == "GET" and path == "/ready":
            if state.orch_ready:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"service": "heterarchy-orchestration-backend", "status": "ready"},
                )
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={"service": "heterarchy-orchestration-backend", "status": "unavailable"},
            )
        if request.method == "GET" and path == "/healthz":
            if state.runner_alive:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"status": "alive", "service": "heterarchy-runner"},
                )
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={"status": "degraded"},
            )
        if request.method == "GET" and path == "/operations/readiness":
            if state.alexandria_offline:
                raise httpx.ConnectError("alexandria down", request=request)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "database": {"reachable": True},
                    "vault": {"exists": True, "readable": True},
                    "rag": {
                        "fts": "HEALTHY",
                        "embedding": state.alexandria_embedding,
                        "vector": state.alexandria_vector,
                        "effective_strategy": state.alexandria_strategy,
                    },
                },
            )
        if request.method == "GET" and path == "/v1/discussions/completions":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"items": [], "nextCursor": None},
            )
        if request.method == "GET" and path.startswith("/v1/discussions/"):
            session_id = path.rsplit("/", maxsplit=1)[-1]
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessionId": session_id,
                    "title": "Doctor Reconcile Session",
                    "turns": [{"turnSeq": 2, "text": "Final conclusion"}],
                    "epochCompletions": [
                        {
                            "epochNumber": 1,
                            "endedAtMs": now_epoch_ms() - 1_000,
                            "conclusionTurnSeq": 2,
                            "terminationReason": "converged",
                            "summaryHeadline": "Recovered by Doctor",
                        }
                    ],
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    return httpx.MockTransport(handle)


def test_s5_system_health_isolates_auxiliary_degradation_from_core_authorities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auxiliary failures never mark coreOperational=False; core outage flips coreOperational=False."""
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/codegraph")
    project_dir = tmp_path / "repo-no-cg"
    project_dir.mkdir()

    degraded_aux = _SystemHealthMockState(
        forge_ready=True,
        orch_ready=True,
        runner_alive=False,
        alexandria_strategy="FTS_ONLY",
        alexandria_embedding="DEGRADED",
        alexandria_vector="DEGRADED",
    )
    builder = GatewayTestClientBuilder().with_handler(
        _make_health_handler(state=degraded_aux).handle_request
    )
    with builder.build_client() as client:
        forwarded = client.get(_SYSTEM_HEALTH_PATH, headers={"X-Forwarded-For": "203.0.113.10"})
        assert forwarded.status_code == status.HTTP_403_FORBIDDEN

        upsert = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_ISO_ID,
                "display_name": "S5 Isolation Repo",
                "host_path": str(project_dir),
            },
        )
        assert upsert.status_code == status.HTTP_200_OK, upsert.text

        health_resp = client.get(f"{_SYSTEM_HEALTH_PATH}?projectId={_PROJECT_ISO_ID}")
        assert health_resp.status_code == status.HTTP_200_OK, health_resp.text
        body = health_resp.json()
        assert body["coreOperational"] is True
        assert body["overallStatus"] == "DEGRADED"
        assert body["degradedAuxiliaryCount"] == 4
        core_by_id = {entry["subsystem"]: entry for entry in body["core"]}
        aux_by_id = {entry["subsystem"]: entry for entry in body["auxiliary"]}
        assert core_by_id["core_forge"]["status"] == "HEALTHY"
        assert core_by_id["core_orchestration"]["status"] == "HEALTHY"
        assert aux_by_id["aux_notifications"]["status"] == "OFFLINE"
        assert aux_by_id["aux_notifications"]["reasonCode"] == "REDIS_DISCONNECTED"
        assert aux_by_id["aux_alexandria"]["status"] == "DEGRADED"
        assert aux_by_id["aux_alexandria"]["reasonCode"] == "VECTOR_FALLBACK_FTS_ONLY"
        assert aux_by_id["aux_alexandria"]["impact"] == "벡터 검색 폴백(FTS 전용 작동 중)"
        assert aux_by_id["aux_codegraph"]["status"] == "DEGRADED"
        assert aux_by_id["aux_codegraph"]["reasonCode"] == "REINDEX_REQUIRED"
        assert aux_by_id["aux_runner"]["status"] == "DEGRADED"

    core_down = _SystemHealthMockState(forge_offline=True, orch_ready=True)
    down_builder = GatewayTestClientBuilder().with_handler(
        _make_health_handler(state=core_down).handle_request
    )
    with down_builder.build_client() as client:
        down_resp = client.get(_SYSTEM_HEALTH_PATH)
        assert down_resp.status_code == status.HTTP_200_OK
        down_body = down_resp.json()
        assert down_body["coreOperational"] is False
        assert down_body["overallStatus"] == "OFFLINE"
        forge_entry = next(item for item in down_body["core"] if item["subsystem"] == "core_forge")
        assert forge_entry["status"] == "OFFLINE"
        assert forge_entry["reasonCode"] == "UPSTREAM_UNREACHABLE"


@pytest.mark.asyncio
async def test_s5_doctor_reconcile_notifications_recovers_to_healthy_idempotently() -> None:
    """Doctor notification reconciliation drains queued retries and returns stable receipts on replay."""
    state = _SystemHealthMockState()
    async with _running_resp_server() as (redis_url, _server_state):
        app = (
            GatewayTestClientBuilder()
            .with_redis_url(redis_url)
            .with_handler(_make_health_handler(state=state).handle_request)
            .build_app()
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51000)),
                base_url="http://127.0.0.1:7979",
            ) as client,
        ):
            reconciler = await app.state.dishka_container.get(ConsoleNotificationReconciler)
            reconciler.enqueue_session_retry(
                session_id="disc-doctor-1",
                recipient_id=local_notification_recipient_id(),
                authorization="Bearer doctor-token",
                is_missed_recovery=True,
            )
            before_health = (await client.get(_SYSTEM_HEALTH_PATH)).json()
            assert before_health["coreOperational"] is True
            aux_notif_before = next(
                item
                for item in before_health["auxiliary"]
                if item["subsystem"] == "aux_notifications"
            )
            assert aux_notif_before["status"] == "DEGRADED"
            assert aux_notif_before["reasonCode"] == "PENDING_NOTIFICATION_RETRIES"

            first_run = await client.post(
                _DOCTOR_RUN_PATH,
                headers={"X-Orchestration-Authorization": "Bearer doctor-token"},
                json={"action": "reconcile_notifications", "requestId": "doctor-idem-1"},
            )
            assert first_run.status_code == status.HTTP_200_OK, first_run.text
            first_receipt = first_run.json()
            assert first_receipt["idempotent"] is True
            assert first_receipt["status"] == "SUCCEEDED"
            assert first_receipt["beforeStatus"] == "DEGRADED"
            assert first_receipt["afterStatus"] == "HEALTHY"
            assert reconciler.pending_retry_count() == 0

            replay_run = await client.post(
                _DOCTOR_RUN_PATH,
                headers={"X-Orchestration-Authorization": "Bearer doctor-token"},
                json={"action": "reconcile_notifications", "requestId": "doctor-idem-1"},
            )
            assert replay_run.status_code == status.HTTP_200_OK
            replay_receipt = replay_run.json()
            assert replay_receipt["receiptId"] == first_receipt["receiptId"]
            assert replay_receipt["beforeStatus"] == "HEALTHY"
            assert replay_receipt["afterStatus"] == "HEALTHY"
            assert replay_receipt["status"] == "SUCCEEDED"


def test_s5_doctor_alexandria_codegraph_scope_playbooks_and_invalid_action_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Alexandria, CodeGraph, and workspace scope Doctor receipts plus fail-closed rejection."""
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/codegraph")
    repo_dir = tmp_path / "repo-cg-doctor"
    repo_dir.mkdir()
    state = _SystemHealthMockState(
        alexandria_strategy="FTS_ONLY",
        alexandria_embedding="DEGRADED",
        alexandria_vector="DEGRADED",
    )
    builder = GatewayTestClientBuilder().with_handler(
        _make_health_handler(state=state).handle_request
    )
    with (
        IsolatedPostgresSchema() as pg_schema,
        builder.with_database_url(pg_schema.database_url).build_client() as client,
    ):
        upsert_cg = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_CG_ID,
                "display_name": "Doctor CG Repo",
                "host_path": str(repo_dir),
            },
        )
        assert upsert_cg.status_code == status.HTTP_200_OK, upsert_cg.text

        alex_resp = client.post(
            _DOCTOR_RUN_PATH,
            json={"action": "probe_alexandria_readiness", "requestId": "alex-1"},
        )
        assert alex_resp.status_code == status.HTTP_200_OK, alex_resp.text
        alex_receipt = alex_resp.json()
        assert alex_receipt["status"] == "DEGRADED"
        assert [step["name"] for step in alex_receipt["steps"]] == [
            "alexandria_database",
            "alexandria_vault",
            "alexandria_rag",
        ]
        assert alex_receipt["recommendedCommands"] == ["heterarchy-alexandria ops readiness"]

        cg_missing = client.post(
            _DOCTOR_RUN_PATH,
            json={
                "action": "probe_codegraph_readiness",
                "projectId": _PROJECT_CG_ID,
                "requestId": "cg-1",
            },
        )
        assert cg_missing.status_code == status.HTTP_200_OK, cg_missing.text
        assert cg_missing.json()["status"] == "DEGRADED"
        assert cg_missing.json()["recommendedCommands"] == [f"codegraph init {repo_dir}"]

        cg_dir = repo_dir / ".codegraph"
        cg_dir.mkdir()
        (cg_dir / "codegraph.db").write_bytes(b"SQLite format 3\x00")
        cg_healthy = client.post(
            _DOCTOR_RUN_PATH,
            json={
                "action": "probe_codegraph_readiness",
                "projectId": _PROJECT_CG_ID,
                "requestId": "cg-1",
            },
        )
        assert cg_healthy.status_code == status.HTTP_200_OK
        assert cg_healthy.json()["receiptId"] == cg_missing.json()["receiptId"]
        assert cg_healthy.json()["status"] == "SUCCEEDED"
        assert cg_healthy.json()["recommendedCommands"] == []

        scope_resp = client.post(
            _DOCTOR_RUN_PATH,
            json={"action": "verify_workspace_scope", "requestId": "scope-1"},
        )
        assert scope_resp.status_code == status.HTTP_200_OK, scope_resp.text
        scope_body = scope_resp.json()
        assert scope_body["status"] == "DEGRADED"
        assert [step["name"] for step in scope_body["steps"]] == [
            "project_inventory",
            "scope_intent_audit",
        ]
        assert scope_body["steps"][1]["reasonCode"] == "SCOPE_UNCERTAIN"

        # Only a confirmed attempt newer than the unfinished one settles the project.
        for age_ms, expected_reason in ((-1, "SCOPE_UNCERTAIN"), (1, "OK")):
            pg_schema.execute_sync(
                sql=(
                    "INSERT INTO console_scope_intents "
                    "(project_id, attempt_id, status, updated_at_ms, payload_json) "
                    "SELECT project_id, $1::text, 'CONFIRMED', updated_at_ms, "
                    "(payload_json::jsonb || jsonb_build_object("
                    "'attempt_id', $1::text, 'status', 'CONFIRMED', 'uncertain_reason', null, "
                    "'created_at_ms', (payload_json::jsonb->>'created_at_ms')::bigint + $2::bigint"
                    "))::text FROM console_scope_intents WHERE status = 'UNCERTAIN'"
                ),
                args=(f"confirmed-{age_ms}", age_ms),
            )
            audited = client.post(_DOCTOR_RUN_PATH, json={"action": "verify_workspace_scope"})
            assert audited.json()["steps"][1]["reasonCode"] == expected_reason, audited.text

        state.forge_unavailable = True
        unavailable = client.post(
            _DOCTOR_RUN_PATH,
            json={"action": "verify_workspace_scope", "projectId": _PROJECT_CG_ID},
        )
        assert unavailable.json()["afterStatus"] == "OFFLINE", unavailable.text

        bad_cases: dict[str, JsonObject] = {
            "unknown_action": {"action": "wipe_all"},
            "extra_field": {"action": "verify_workspace_scope", "unexpected": True},
        }
        for case_id, bad_payload in bad_cases.items():
            bad_resp = client.post(_DOCTOR_RUN_PATH, json=bad_payload)
            assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                case_id,
                bad_resp.text,
            )

    clean_builder = GatewayTestClientBuilder().with_handler(
        _make_health_handler(state=_SystemHealthMockState()).handle_request
    )
    with clean_builder.build_client() as clean_client:
        clean_scope = clean_client.post(
            _DOCTOR_RUN_PATH,
            json={"action": "verify_workspace_scope", "requestId": "scope-clean"},
        )
        assert clean_scope.status_code == status.HTTP_200_OK, clean_scope.text
        assert clean_scope.json()["status"] == "SUCCEEDED"
        assert clean_scope.json()["steps"][1]["reasonCode"] == "OK"

    offline_builder = GatewayTestClientBuilder().with_handler(
        _make_health_handler(state=_SystemHealthMockState(forge_offline=True)).handle_request
    )
    with offline_builder.build_client() as offline_client:
        offline_scope = offline_client.post(
            _DOCTOR_RUN_PATH,
            json={"action": "verify_workspace_scope", "requestId": "scope-offline"},
        )
        assert offline_scope.status_code == status.HTTP_200_OK, offline_scope.text
        offline_body = offline_scope.json()
        assert offline_body["status"] == "FAILED"
        assert offline_body["beforeStatus"] == "OFFLINE"
        assert offline_body["afterStatus"] == "OFFLINE"
