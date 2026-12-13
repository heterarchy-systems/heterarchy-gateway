"""Tests for Console Project Forge + Orchestration workspace scope provisioning."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import FastAPI, HTTPException, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap import SharedProvider, create_app
from app.console.application.hub import console_project_scope_app
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.database.console_db_engine import ConsoleDatabase
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder
from tests.shared.postgres_test_schema import (
    IsolatedPostgresSchema,
    ensure_test_schema,
)

_PROJECT_UUID = "fa4d3418-6e8c-4ffe-8a6a-b645a7c20a34"
_ADOPTED_WORKSPACE_UUID = "77777777-7777-4777-8777-777777777777"
_ALT_LOCATION_UUID = "99999999-9999-4999-8999-999999999999"
_OPERATOR_TOKEN = "operator-secret-diag-token"  # noqa: S105

type AsyncRequestHandler = Callable[[httpx.Request], Awaitable[httpx.Response]]


class _AsyncMockHttpProvider(Provider):
    def __init__(self, handler: AsyncRequestHandler) -> None:
        super().__init__()
        self._handler = handler

    @provide(scope=Scope.APP)
    async def provide_console_database(
        self,
        database_settings: DatabaseSettings,
    ) -> AsyncIterator[ConsoleDatabase]:
        await ensure_test_schema(database_url=database_settings.database_url)
        database = ConsoleDatabase.from_settings(settings=database_settings)
        try:
            yield database
        finally:
            await database.dispose()

    @provide(scope=Scope.APP)
    async def provide_client(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handler),
            timeout=httpx.Timeout(5.0),
        ) as client:
            yield client


def _build_async_app(
    *,
    database_url: str,
    handler: AsyncRequestHandler,
    local_auth_fallback_dir: Path | None = None,
) -> FastAPI:
    settings = (
        GatewaySettingsBuilder()
        .with_database_url(database_url)
        .with_local_auth_fallback_dir(path=local_auth_fallback_dir)
        .build()
    )
    container = make_async_container(
        SharedProvider(settings),
        _AsyncMockHttpProvider(handler),
        FastapiProvider(),
    )
    return create_app(settings, container=container)


def _setup_operator_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    auth_dir = tmp_path / "gateway-auth"
    auth_dir.mkdir(parents=True, exist_ok=True)
    (auth_dir / "forge-api.token").write_text("forge-secret-token", encoding="utf-8")
    (auth_dir / "operator.token").write_text(_OPERATOR_TOKEN, encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    return {"Authorization": f"Bearer {_OPERATOR_TOKEN}"}


def _read_scope_intent_rows(
    pg_schema: IsolatedPostgresSchema,
) -> dict[tuple[str, str], str]:
    rows = pg_schema.fetch_rows_sync(
        sql=(
            "SELECT project_id, attempt_id, payload_json "
            "FROM console_scope_intents ORDER BY project_id ASC, attempt_id ASC"
        ),
    )
    return {(str(row[0]), str(row[1])): str(row[2]) for row in rows}


def _insert_scope_intent_row(
    pg_schema: IsolatedPostgresSchema,
    *,
    project_id: str,
    attempt_id: str,
    status_value: str,
    updated_at_ms: int,
    payload_json: str,
) -> None:
    pg_schema.execute_sync(
        sql=(
            "INSERT INTO console_scope_intents "
            "(project_id, attempt_id, status, updated_at_ms, payload_json) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (project_id, attempt_id) DO UPDATE SET "
            "status = EXCLUDED.status, "
            "updated_at_ms = EXCLUDED.updated_at_ms, "
            "payload_json = EXCLUDED.payload_json"
        ),
        args=(project_id, attempt_id, status_value, updated_at_ms, payload_json),
    )


def _delete_project_directly_in_db(
    pg_schema: IsolatedPostgresSchema,
    *,
    project_id: str,
    workspace_id: str,
) -> None:
    pg_schema.execute_sync(
        sql="DELETE FROM console_projects WHERE project_id = $1",
        args=(project_id,),
    )
    for target_id in sorted({project_id, workspace_id}):
        pg_schema.execute_sync(
            sql="""
            INSERT INTO console_item_metadata
                (item_kind, item_id, workspace_id, custom_title, is_favorite, is_deleted,
                 parent_item_id, execution_mode, updated_at_ms)
            VALUES ('workspace', $1, $2, NULL, FALSE, TRUE, NULL, NULL, 1700000099999)
            ON CONFLICT (item_kind, item_id) DO UPDATE SET
                workspace_id = EXCLUDED.workspace_id,
                custom_title = EXCLUDED.custom_title,
                is_favorite = EXCLUDED.is_favorite,
                is_deleted = EXCLUDED.is_deleted,
                parent_item_id = EXCLUDED.parent_item_id,
                execution_mode = EXCLUDED.execution_mode,
                updated_at_ms = EXCLUDED.updated_at_ms
            """,
            args=(target_id, target_id),
        )
    rows = pg_schema.fetch_rows_sync(
        sql="SELECT attempt_id, payload_json FROM console_scope_intents WHERE project_id = $1",
        args=(project_id,),
    )
    for attempt_id, raw in rows:
        parsed = json.loads(str(raw))
        if isinstance(parsed, dict):
            parsed["delete_requested"] = True
            parsed["updated_at_ms"] = 1_700_000_099_999
            pg_schema.execute_sync(
                sql=(
                    "UPDATE console_scope_intents "
                    "SET updated_at_ms = $1, payload_json = $2 "
                    "WHERE project_id = $3 AND attempt_id = $4"
                ),
                args=(1_700_000_099_999, json.dumps(parsed), project_id, str(attempt_id)),
            )


def _b64_nopad(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def test_console_project_ensure_scope_idempotent_auth_isolation_and_upsert_autoprovision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify auto-provision on create, idempotent ensure-scope replay, and token isolation."""
    state_dir = tmp_path / "state"
    auth_dir = tmp_path / "gateway-auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "forge-api.token").write_text("forge-secret-token", encoding="utf-8")
    (auth_dir / "operator.token").write_text("operator-fallback-token", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(state_dir))

    project_dir = tmp_path / "herterarchy"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "0123456789abcdef0123456789abcdef"

    forge_locations: list[JsonObject] = []
    forge_workspaces: dict[str, JsonObject] = {}
    orch_scopes: dict[str, JsonObject] = {}
    calls: list[tuple[str, str, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.headers.get("authorization")))
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None

        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {"entries": list(forge_locations)},
                },
            )

        if request.url.path == "/api/v1/commands/location.register":
            assert isinstance(body, dict)
            payload = body["payload"]
            assert isinstance(payload, dict)
            entry: JsonObject = {
                "location_id": payload["location_id"],
                "display_name": payload["name"],
                "revision": 1,
                "state": "enabled",
            }
            forge_locations.append(entry)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": entry,
                },
            )

        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            payload = body["payload"]
            assert isinstance(payload, dict)
            locator = str(payload["locator"])
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": forge_workspaces.get(locator),
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )

        if request.url.path == "/api/v1/commands/workspace.register":
            assert isinstance(body, dict)
            payload = body["payload"]
            assert isinstance(payload, dict)
            locator = str(payload["locator"])
            ws_obj: JsonObject = {
                "workspace_id": payload["proposed_workspace_id"],
                "workspace_revision": 1,
                "location_id": expected_location_id,
                "root_path_base64": _b64_nopad(str(resolved_dir)),
                "root_fingerprint": payload["expected_root_fingerprint"],
                "created_at_ms": 1_700_000_000_000,
                "updated_at_ms": 1_700_000_000_000,
            }
            forge_workspaces[locator] = ws_obj
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "status": "confirmed",
                        "confirmed": True,
                        "workspace": ws_obj,
                        "locator": locator,
                    },
                },
            )

        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=list(orch_scopes.values()))

        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            assert isinstance(body, dict)
            scope = body["scope"]
            assert isinstance(scope, dict)
            expected_rev = body["expectedRevision"]
            assert isinstance(expected_rev, int)
            ws_id = str(scope["workspaceId"])
            record: JsonObject = {
                "workspaceId": ws_id,
                "locationId": scope["locationId"],
                "locationRevision": scope["locationRevision"],
                "workspaceRevision": scope["workspaceRevision"],
                "locator": scope["locator"],
                "active": True,
                "revision": expected_rev + 1,
                "generation": 1,
                "updatedAtMs": 1_700_000_000_100,
                "replayed": False,
            }
            orch_scopes[ws_id] = record
            return httpx.Response(status.HTTP_200_OK, json=record)

        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _PROJECT_UUID, "scope": orch_scopes.get(_PROJECT_UUID)},
            )

        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=auth_dir)
        .with_handler(handle)
        .build_client()
    ) as client:
        missing = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert missing.status_code == status.HTTP_404_NOT_FOUND
        assert calls == []

        # Upsert auto-provisions Location, Workspace, and Orchestration Scope cleanly.
        created = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_UUID,
                "display_name": "herterarchy",
                "host_path": str(project_dir),
            },
        )
        assert created.status_code == status.HTTP_200_OK
        assert expected_locator in forge_workspaces
        assert _PROJECT_UUID in orch_scopes
        assert [path for _method, path, _auth in calls] == [
            "/api/v1/commands/location.list",
            "/api/v1/commands/location.register",
            "/api/v1/commands/workspace.registration_probe",
            "/api/v1/commands/workspace.register",
            "/internal/v1/workspaces/scopes",
            "/internal/v1/workspaces/scopes",
            f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes",
        ]

        # Idempotent replay with caller operator Authorization must NOT send operator token to Forge
        # and must issue ZERO Forge/Orchestration mutations while verifying active readback.
        calls.clear()
        ensured = client.post(
            f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope",
            headers={"Authorization": "Bearer caller-operator-token"},
        )
        assert ensured.status_code == status.HTTP_200_OK
        assert ensured.json() == {
            "projectId": _PROJECT_UUID,
            "workspaceId": _PROJECT_UUID,
            "displayName": "herterarchy",
            "hostPath": str(resolved_dir),
            "locationId": expected_location_id,
            "locationRevision": 1,
            "workspaceRevision": 1,
            "locator": expected_locator,
            "scopeRevision": 1,
            "generation": 1,
            "active": True,
        }
        assert calls == [
            ("POST", "/api/v1/commands/location.list", "Bearer forge-secret-token"),
            ("POST", "/api/v1/commands/workspace.registration_probe", "Bearer forge-secret-token"),
            ("GET", "/internal/v1/workspaces/scopes", "Bearer caller-operator-token"),
            (
                "GET",
                f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes",
                "Bearer caller-operator-token",
            ),
        ]


def test_console_project_ensure_scope_recovers_root_conflict_via_inventory_and_rejects_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recover via workspace.inventory on WORKSPACE_ROOT_CONFLICT and reject symlinked paths."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    real_dir = tmp_path / "real-repo"
    real_dir.mkdir()
    resolved_real = real_dir.resolve(strict=True)
    symlink_dir = tmp_path / "linked-repo"
    symlink_dir.symlink_to(real_dir)
    existing_locator = f"hf1:{_ALT_LOCATION_UUID}:2:{_b64_nopad('real-repo')}"

    orch_scopes: dict[str, JsonObject] = {
        _PROJECT_UUID: {
            "workspaceId": _PROJECT_UUID,
            "locationId": _ALT_LOCATION_UUID,
            "locationRevision": 1,
            "workspaceRevision": 1,
            "locator": f"hf1:{_ALT_LOCATION_UUID}:1:{_b64_nopad('real-repo')}",
            "active": True,
            "revision": 2,
            "generation": 1,
            "updatedAtMs": 1_700_000_000_000,
            "replayed": False,
        }
    }

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None

        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": _ALT_LOCATION_UUID,
                                "display_name": "Preexisting Root",
                                "revision": 2,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )

        if request.url.path == "/api/v1/commands/location.register":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_409_CONFLICT,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": False,
                    "error": {
                        "code": "WORKSPACE_ROOT_CONFLICT",
                        "message": "Conflict with an existing Workspace root",
                        "category": "conflict",
                        "retryable": False,
                        "recovery_action": "read_back",
                        "recovery_hint": "",
                        "readback": None,
                    },
                },
            )

        if request.url.path == "/api/v1/commands/workspace.inventory":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "location_id": _ALT_LOCATION_UUID,
                        "location_revision": 2,
                        "entries": [
                            {
                                "status": "registered",
                                "locator": existing_locator,
                                "display_name": "real-repo",
                                "workspace": {
                                    "workspace_id": _PROJECT_UUID,
                                    "workspace_revision": 3,
                                    "location_id": _ALT_LOCATION_UUID,
                                    "root_path_base64": _b64_nopad(str(resolved_real)),
                                    "root_fingerprint": "fedcba9876543210fedcba9876543210",
                                    "created_at_ms": 1_700_000_000_000,
                                    "updated_at_ms": 1_700_000_000_000,
                                },
                            }
                        ],
                    },
                },
            )

        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": existing_locator,
                        "root_fingerprint": "fedcba9876543210fedcba9876543210",
                        "workspace": {
                            "workspace_id": _PROJECT_UUID,
                            "workspace_revision": 3,
                            "location_id": _ALT_LOCATION_UUID,
                            "root_path_base64": _b64_nopad(str(resolved_real)),
                            "root_fingerprint": "fedcba9876543210fedcba9876543210",
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )

        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=list(orch_scopes.values()))

        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            assert isinstance(body, dict)
            assert body["expectedRevision"] == 2
            scope = body["scope"]
            assert isinstance(scope, dict)
            updated: JsonObject = {
                "workspaceId": scope["workspaceId"],
                "locationId": scope["locationId"],
                "locationRevision": scope["locationRevision"],
                "workspaceRevision": scope["workspaceRevision"],
                "locator": scope["locator"],
                "active": True,
                "revision": 3,
                "generation": 2,
                "updatedAtMs": 1_700_000_001_000,
                "replayed": False,
            }
            orch_scopes[str(scope["workspaceId"])] = updated
            return httpx.Response(status.HTTP_200_OK, json=updated)

        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _PROJECT_UUID, "scope": orch_scopes.get(_PROJECT_UUID)},
            )

        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handle).build_client() as client:
        sym_create = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "display_name": "Linked",
                "host_path": str(symlink_dir),
            },
        )
        assert sym_create.status_code == status.HTTP_200_OK
        sym_ensure = client.post(
            "/diagnostics/console/projects/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/ensure-scope"
        )
        assert sym_ensure.status_code == status.HTTP_400_BAD_REQUEST

        real_create = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_UUID,
                "display_name": "Real Repo",
                "host_path": str(real_dir),
            },
        )
        assert real_create.status_code == status.HTTP_200_OK

        recovered = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert recovered.status_code == status.HTTP_200_OK
        assert recovered.json() == {
            "projectId": _PROJECT_UUID,
            "workspaceId": _PROJECT_UUID,
            "displayName": "Real Repo",
            "hostPath": str(resolved_real),
            "locationId": _ALT_LOCATION_UUID,
            "locationRevision": 2,
            "workspaceRevision": 3,
            "locator": existing_locator,
            "scopeRevision": 3,
            "generation": 2,
            "active": True,
        }


def test_ensure_scope_rejects_replayed_register_receipt_after_unregister(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject historical replayed=true Orchestration receipt when current scope is unregistered."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "replay-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "11112222333344445555666677778888"
    expected_request_id = str(
        uuid5(
            NAMESPACE_URL,
            f"heterarchy-orch-scope-v1:0:{_PROJECT_UUID}:{expected_location_id}:1:1:{expected_locator}",
        )
    )

    ws_obj: JsonObject = {
        "workspace_id": _PROJECT_UUID,
        "workspace_revision": 1,
        "location_id": expected_location_id,
        "root_path_base64": _b64_nopad(str(resolved_dir)),
        "root_fingerprint": expected_fingerprint,
        "created_at_ms": 1_700_000_000_000,
        "updated_at_ms": 1_700_000_000_000,
    }
    scope_active = True
    register_request_ids: list[str] = []
    fetch_calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": ws_obj,
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            assert isinstance(body, dict)
            register_request_ids.append(str(body["requestId"]))
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "locationId": expected_location_id,
                    "locationRevision": 1,
                    "workspaceRevision": 1,
                    "locator": expected_locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_100,
                    "replayed": not scope_active,
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            fetch_calls.append(request.url.path)
            if not scope_active:
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"workspaceId": _PROJECT_UUID, "scope": None},
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "scope": {
                        "workspaceId": _PROJECT_UUID,
                        "locationId": expected_location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 1,
                        "locator": expected_locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": 1_700_000_000_100,
                        "replayed": False,
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        created = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_UUID,
                "display_name": "Replay Repo",
                "host_path": str(project_dir),
            },
        )
        assert created.status_code == status.HTTP_200_OK
        assert register_request_ids == [expected_request_id]
        assert len(fetch_calls) == 1

        # Simulate Orchestration unregistering the scope while preserving historical mutation replay.
        scope_active = False
        replayed = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert replayed.status_code == status.HTTP_409_CONFLICT
        assert register_request_ids == [expected_request_id, expected_request_id]
        assert len(fetch_calls) == 2

        diag = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag.status_code == status.HTTP_200_OK
        statuses = {item["status"] for item in diag.json()["items"]}
        reasons = {item["uncertain_reason"] for item in diag.json()["items"]}
        assert "UNCERTAIN" in statuses
        assert "orchestration_replay_unconfirmed" in reasons


def test_concurrent_upsert_same_new_path_lock_serialization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serialize two concurrent upserts for the same new path via canonical path reservation lock."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "concurrent-new-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "aaaa1111bbbb2222cccc3333dddd4444"
    pg_schema = IsolatedPostgresSchema()

    first_in_forge = asyncio.Event()
    release_first_forge = asyncio.Event()
    forge_in_flight = 0
    max_forge_concurrency = 0
    registered_ws: dict[str, JsonObject] = {}
    orch_scopes: dict[str, JsonObject] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal forge_in_flight, max_forge_concurrency
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            forge_in_flight += 1
            max_forge_concurrency = max(max_forge_concurrency, forge_in_flight)
            try:
                if not first_in_forge.is_set():
                    first_in_forge.set()
                    await release_first_forge.wait()
            finally:
                forge_in_flight -= 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": registered_ws.get(expected_locator),
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.register":
            assert isinstance(body, dict)
            payload = body["payload"]
            assert isinstance(payload, dict)
            ws_obj: JsonObject = {
                "workspace_id": payload["proposed_workspace_id"],
                "workspace_revision": 1,
                "location_id": expected_location_id,
                "root_path_base64": _b64_nopad(str(resolved_dir)),
                "root_fingerprint": expected_fingerprint,
                "created_at_ms": 1_700_000_000_000,
                "updated_at_ms": 1_700_000_000_000,
            }
            registered_ws[expected_locator] = ws_obj
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "status": "confirmed",
                        "confirmed": True,
                        "workspace": ws_obj,
                        "locator": expected_locator,
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=list(orch_scopes.values()))
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            assert isinstance(body, dict)
            scope = body["scope"]
            assert isinstance(scope, dict)
            ws_id = str(scope["workspaceId"])
            record: JsonObject = {
                "workspaceId": ws_id,
                "locationId": scope["locationId"],
                "locationRevision": scope["locationRevision"],
                "workspaceRevision": scope["workspaceRevision"],
                "locator": scope["locator"],
                "active": True,
                "revision": 1,
                "generation": 1,
                "updatedAtMs": 1_700_000_000_100,
                "replayed": False,
            }
            orch_scopes[ws_id] = record
            return httpx.Response(status.HTTP_200_OK, json=record)
        if request.method == "GET" and request.url.path.startswith("/internal/v1/workspaces/"):
            ws_id = request.url.path.split("/")[4]
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": ws_id, "scope": orch_scopes.get(ws_id)},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async def exercise() -> None:
        app = _build_async_app(
            database_url=pg_schema.database_url,
            handler=handle,
            local_auth_fallback_dir=tmp_path / "gateway-auth",
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            req1 = asyncio.create_task(
                client.post(
                    "/diagnostics/console/projects",
                    json={"display_name": "First Name", "host_path": str(project_dir)},
                )
            )
            await first_in_forge.wait()
            req2 = asyncio.create_task(
                client.post(
                    "/diagnostics/console/projects",
                    json={"display_name": "Second Name", "host_path": f"{project_dir}/"},
                )
            )
            await asyncio.sleep(0.05)
            # Req2 must wait on the canonical path lock held by Req1 through best-effort provisioning.
            assert not req2.done()
            assert max_forge_concurrency == 1
            # DB must still hold First Name (Req2 must not write before Req1 finishes provisioning).
            rows_during_hold = await pg_schema.fetch_rows(
                sql="SELECT display_name FROM console_projects"
            )
            assert rows_during_hold == [("First Name",)]
            release_first_forge.set()
            resp1, resp2 = await asyncio.gather(req1, req2)
            assert resp1.status_code == status.HTTP_200_OK
            assert resp2.status_code == status.HTTP_200_OK
            assert max_forge_concurrency == 1
            projects = (await client.get("/diagnostics/console/projects")).json()["projects"]
            assert len(projects) == 1
            assert projects[0]["display_name"] == "Second Name"

    with pg_schema:
        asyncio.run(exercise())


def test_delete_race_by_adopted_workspace_id_fences_and_tombstones_both_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Delete arriving with adopted workspace_id serializes with ensure_scope and tombstones both IDs."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "adopted-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "bbbb2222cccc3333dddd4444eeee5555"
    pg_schema = IsolatedPostgresSchema()

    adopted_ws: JsonObject = {
        "workspace_id": _ADOPTED_WORKSPACE_UUID,
        "workspace_revision": 2,
        "location_id": expected_location_id,
        "root_path_base64": _b64_nopad(str(resolved_dir)),
        "root_fingerprint": expected_fingerprint,
        "created_at_ms": 1_700_000_000_000,
        "updated_at_ms": 1_700_000_000_000,
    }
    pause_before_orch = False
    in_list_scopes = asyncio.Event()
    release_list_scopes = asyncio.Event()
    register_calls = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal register_calls
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": adopted_ws,
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            if pause_before_orch:
                in_list_scopes.set()
                await release_list_scopes.wait()
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            register_calls += 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _ADOPTED_WORKSPACE_UUID,
                    "locationId": expected_location_id,
                    "locationRevision": 1,
                    "workspaceRevision": 2,
                    "locator": expected_locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_200,
                    "replayed": False,
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_ADOPTED_WORKSPACE_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _ADOPTED_WORKSPACE_UUID,
                    "scope": {
                        "workspaceId": _ADOPTED_WORKSPACE_UUID,
                        "locationId": expected_location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 2,
                        "locator": expected_locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": 1_700_000_000_200,
                        "replayed": False,
                    },
                },
            )
        workspace_id = request.url.path.removeprefix("/internal/v1/workspaces/")
        if request.url.path.endswith("/organization") and workspace_id != request.url.path:
            # Project delete reads each workspace's Organization first; none exists here.
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": workspace_id.removesuffix("/organization"),
                    "organization": None,
                    "activity": None,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async def exercise() -> None:
        nonlocal pause_before_orch
        app = _build_async_app(
            database_url=pg_schema.database_url,
            handler=handle,
            local_auth_fallback_dir=tmp_path / "gateway-auth",
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # Step 1: upsert creates project P and adopts workspace W != P.
            upserted = await client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Adopted Repo",
                    "host_path": str(project_dir),
                },
            )
            assert upserted.status_code == status.HTTP_200_OK

            # Step 2: item-metadata(workspace) tombstone on adopted workspace W blocks ensure-scope.
            hide_w = await client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "workspace",
                    "item_id": _ADOPTED_WORKSPACE_UUID,
                    "is_deleted": True,
                },
            )
            assert hide_w.status_code == status.HTTP_200_OK
            blocked_by_w = await client.post(
                f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope"
            )
            assert blocked_by_w.status_code == status.HTTP_409_CONFLICT

            # Unhide W, then race ensure-scope(P) against DELETE /projects/{W}.
            unhide_w = await client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "workspace",
                    "item_id": _ADOPTED_WORKSPACE_UUID,
                    "is_deleted": False,
                },
            )
            assert unhide_w.status_code == status.HTTP_200_OK

            pause_before_orch = True
            ensure_task = asyncio.create_task(
                client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
            )
            await in_list_scopes.wait()
            delete_task = asyncio.create_task(
                client.delete(f"/diagnostics/console/projects/{_ADOPTED_WORKSPACE_UUID}")
            )
            await asyncio.sleep(0.05)
            # DELETE by adopted workspace_id W must serialize behind ensure_scope(P) via alias lock.
            assert not delete_task.done()
            release_list_scopes.set()
            ensure_resp, delete_resp = await asyncio.gather(ensure_task, delete_task)
            assert ensure_resp.status_code == status.HTTP_200_OK
            assert delete_resp.status_code == status.HTTP_200_OK
            assert delete_resp.json()["projects"] == []

            meta = (await client.get("/diagnostics/console/item-metadata")).json()["items"]
            deleted_ws_ids = {
                item["item_id"]
                for item in meta
                if item["item_kind"] == "workspace" and item["is_deleted"] is True
            }
            assert {_PROJECT_UUID, _ADOPTED_WORKSPACE_UUID}.issubset(deleted_ws_ids)

            diag = await client.get(
                f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
                headers=auth_headers,
            )
            assert diag.status_code == status.HTTP_200_OK
            items = diag.json()["items"]
            assert items
            assert all(item["delete_requested"] is True for item in items)
            assert all(item["project_exists"] is False for item in items)

    with pg_schema:
        asyncio.run(exercise())


def test_adopted_project_owns_its_organization_through_the_adopted_workspace_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A re-registered folder adopts a tombstoned workspace id; its Organization lives there."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "re-registered-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    location_id = str(uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}"))
    locator = f"hf1:{location_id}:1:{_b64_nopad(resolved_dir.name)}"
    fingerprint = "cccc3333dddd4444eeee5555ffff6666"
    organization_id = "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b"
    profile_id = "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c"
    scope: JsonObject = {
        "workspaceId": _ADOPTED_WORKSPACE_UUID,
        "locationId": location_id,
        "locationRevision": 1,
        "workspaceRevision": 2,
        "locator": locator,
        "active": True,
        "revision": 1,
        "generation": 1,
        "updatedAtMs": 1_700_000_000_200,
        "replayed": False,
    }
    create_bodies: list[JsonValue] = []
    pg_schema = IsolatedPostgresSchema()

    async def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        path = request.url.path
        if path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            entry: JsonObject = {
                "location_id": location_id,
                "display_name": "Root",
                "revision": 1,
                "state": "enabled",
            }
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {"entries": [entry]},
                },
            )
        if path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            workspace: JsonObject = {
                "workspace_id": _ADOPTED_WORKSPACE_UUID,
                "workspace_revision": 2,
                "location_id": location_id,
                "root_path_base64": _b64_nopad(str(resolved_dir)),
                "root_fingerprint": fingerprint,
                "created_at_ms": 1_700_000_000_000,
                "updated_at_ms": 1_700_000_000_000,
            }
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": locator,
                        "root_fingerprint": fingerprint,
                        "workspace": workspace,
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if path == "/internal/v1/workspaces/scopes":
            reply: JsonValue = [] if request.method == "GET" else scope
            return httpx.Response(status.HTTP_200_OK, json=reply)
        if path == f"/internal/v1/workspaces/{_ADOPTED_WORKSPACE_UUID}/scopes":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _ADOPTED_WORKSPACE_UUID, "scope": scope},
            )
        if path == f"/internal/v1/workspaces/{_ADOPTED_WORKSPACE_UUID}/organization":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _ADOPTED_WORKSPACE_UUID,
                    "organization": None,
                    "activity": None,
                },
            )
        if path == "/internal/v1/organizations/create":
            create_bodies.append(body)
            organization: JsonObject = {
                "organizationId": organization_id,
                "displayName": "Repo Org",
                "purpose": "",
                "state": "ACTIVE",
                "revision": 1,
                "orchestrator": {
                    "profileId": profile_id,
                    "participationId": "7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d",
                    "displayName": None,
                },
                "createdAtMs": 1_700_000_000_300,
                "updatedAtMs": 1_700_000_000_300,
                "workspaceId": _ADOPTED_WORKSPACE_UUID,
            }
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={"organization": organization, "replayed": False},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async def exercise() -> None:
        app = _build_async_app(
            database_url=pg_schema.database_url,
            handler=handle,
            local_auth_fallback_dir=tmp_path / "gateway-auth",
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # A deleted project that had adopted W left W tombstoned.
            hidden = await client.post(
                "/diagnostics/console/item-metadata",
                json={
                    "item_kind": "workspace",
                    "item_id": _ADOPTED_WORKSPACE_UUID,
                    "is_deleted": True,
                },
            )
            assert hidden.status_code == status.HTTP_200_OK
            registered = await client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Re-registered Repo",
                    "host_path": str(project_dir),
                },
            )
            assert registered.status_code == status.HTTP_200_OK
            [project] = (await client.get("/diagnostics/console/projects")).json()["projects"]
            assert (project["project_id"], project["workspace_id"]) == (
                _PROJECT_UUID,
                _ADOPTED_WORKSPACE_UUID,
            )

            read = await client.get(f"/orchestrations/projects/{_PROJECT_UUID}/organization")
            assert read.status_code == status.HTTP_200_OK, read.text
            assert read.json() == {
                "projectId": _PROJECT_UUID,
                "workspaceId": _ADOPTED_WORKSPACE_UUID,
                "organization": None,
                "activity": None,
            }
            unknown = await client.get(
                f"/orchestrations/projects/{_ADOPTED_WORKSPACE_UUID}/organization"
            )
            assert unknown.status_code == status.HTTP_404_NOT_FOUND
            assert unknown.json()["code"] == "PROJECT_NOT_FOUND"

            request: JsonObject = {
                "requestId": "8b9c0d1e-2f3a-4b4c-9d5e-6f7a8b9c0d1e",
                "organizationId": organization_id,
                "displayName": "Repo Org",
                "purpose": "",
                "orchestratorProfileId": profile_id,
            }
            created = await client.post(
                f"/orchestrations/projects/{_PROJECT_UUID}/organization/create", json=request
            )
            assert created.status_code == status.HTTP_201_CREATED, created.text
            assert created.json()["organization"]["workspaceId"] == _ADOPTED_WORKSPACE_UUID
            assert create_bodies == [{**request, "workspaceId": _ADOPTED_WORKSPACE_UUID}]

    with pg_schema:
        asyncio.run(exercise())


def test_intent_in_flight_and_uncertain_preserved_across_app_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve IN_FLIGHT (cancelled mid-remote) and UNCERTAIN (timeout) records across app rebuild."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "restart-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "cccc3333dddd4444eeee5555ffff6666"
    pg_schema = IsolatedPostgresSchema()

    mode = "timeout"
    in_remote = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": {
                            "workspace_id": _PROJECT_UUID,
                            "workspace_revision": 1,
                            "location_id": expected_location_id,
                            "root_path_base64": _b64_nopad(str(resolved_dir)),
                            "root_fingerprint": expected_fingerprint,
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            if mode == "timeout":
                raise httpx.ReadTimeout("orch register timed out", request=request)
            in_remote.set()
            await asyncio.sleep(30.0)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    async def exercise() -> None:
        nonlocal mode
        # App instance 1: produce an UNCERTAIN record (timeout) and an IN_FLIGHT record (cancelled).
        app1 = _build_async_app(
            database_url=pg_schema.database_url,
            handler=handle,
            local_auth_fallback_dir=tmp_path / "gateway-auth",
        )
        async with (
            app1.router.lifespan_context(app1),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app1),
                base_url="http://testserver",
            ) as client1,
        ):
            created = await client1.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Restart Repo",
                    "host_path": str(project_dir),
                },
            )
            assert created.status_code == status.HTTP_200_OK

            mode = "cancel"
            cancelled_task = asyncio.create_task(
                client1.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
            )
            await in_remote.wait()
            cancelled_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled_task

        # App instance 2: brand new FastAPI + Dishka container over the same PostgreSQL schema.
        app2 = _build_async_app(
            database_url=pg_schema.database_url,
            handler=handle,
            local_auth_fallback_dir=tmp_path / "gateway-auth",
        )
        async with (
            app2.router.lifespan_context(app2),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app2),
                base_url="http://testserver",
            ) as client2,
        ):
            diag = await client2.get(
                f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
                headers=auth_headers,
            )
            assert diag.status_code == status.HTTP_200_OK
            items = diag.json()["items"]
            statuses = {item["status"] for item in items}
            assert "UNCERTAIN" in statuses
            assert "IN_FLIGHT" in statuses

    with pg_schema:
        asyncio.run(exercise())


def test_subsequent_success_preserves_prior_uncertain_intent_and_single_none_read_does_not_clear(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Subsequent success with new revision must never erase earlier UNCERTAIN records."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "preserve-uncertain-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "dddd4444eeee5555ffff666600001111"

    ws_revision = 1
    orch_mode = "missing_readback"

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": {
                            "workspace_id": _PROJECT_UUID,
                            "workspace_revision": ws_revision,
                            "location_id": expected_location_id,
                            "root_path_base64": _b64_nopad(str(resolved_dir)),
                            "root_fingerprint": expected_fingerprint,
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "locationId": expected_location_id,
                    "locationRevision": 1,
                    "workspaceRevision": ws_revision,
                    "locator": expected_locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_200,
                    "replayed": False,
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            if orch_mode == "missing_readback":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={"workspaceId": _PROJECT_UUID, "scope": None},
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "scope": {
                        "workspaceId": _PROJECT_UUID,
                        "locationId": expected_location_id,
                        "locationRevision": 1,
                        "workspaceRevision": ws_revision,
                        "locator": expected_locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": 1_700_000_000_200,
                        "replayed": False,
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        # Upsert attempt sees scope=None on readback -> records UNCERTAIN (single None read does not clear).
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Preserve Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        diag_before = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag_before.status_code == status.HTTP_200_OK
        uncertain_before = [
            item for item in diag_before.json()["items"] if item["status"] == "UNCERTAIN"
        ]
        assert len(uncertain_before) == 1
        prior_attempt_id = uncertain_before[0]["attempt_id"]

        # Subsequent attempt with different input (workspace_revision=2) succeeds.
        ws_revision = 2
        orch_mode = "ok"
        ensured = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert ensured.status_code == status.HTTP_200_OK

        diag_after = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag_after.status_code == status.HTTP_200_OK
        by_attempt = {item["attempt_id"]: item for item in diag_after.json()["items"]}
        assert prior_attempt_id in by_attempt
        assert by_attempt[prior_attempt_id]["status"] == "UNCERTAIN"
        assert any(item["status"] == "CONFIRMED" for item in by_attempt.values())


def test_capacity_exceeded_corrupted_and_unknown_version_intents_block_with_zero_remote_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse remote calls (0 outbound requests) on capacity overflow, corrupted JSON, or unknown version."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "gate-repo"
    project_dir.mkdir()
    remote_calls: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        remote_calls.append((request.method, request.url.path))
        return httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR, json={"detail": "unexpected"})

    with (
        IsolatedPostgresSchema() as pg_schema,
        GatewayTestClientBuilder()
        .with_database_url(pg_schema.database_url)
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client() as client,
    ):
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Gate Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )

        # 1. Corrupted intent record for this project -> 409 and 0 remote calls.
        _insert_scope_intent_row(
            pg_schema,
            project_id=_PROJECT_UUID,
            attempt_id="corrupt-1",
            status_value="UNCERTAIN",
            updated_at_ms=1_700_000_000_000,
            payload_json="{not valid json",
        )
        remote_calls.clear()
        corrupt_resp = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert corrupt_resp.status_code == status.HTTP_409_CONFLICT
        assert remote_calls == []

        # 2. Unknown schema_version record -> 409 and 0 remote calls.
        pg_schema.execute_sync(
            sql="DELETE FROM console_scope_intents WHERE project_id = $1 AND attempt_id = $2",
            args=(_PROJECT_UUID, "corrupt-1"),
        )
        _insert_scope_intent_row(
            pg_schema,
            project_id=_PROJECT_UUID,
            attempt_id="future-v99",
            status_value="UNCERTAIN",
            updated_at_ms=1_700_000_000_000,
            payload_json=json.dumps(
                {
                    "schema_version": 99,
                    "project_id": _PROJECT_UUID,
                    "attempt_id": "future-v99",
                    "status": "UNCERTAIN",
                }
            ),
        )
        remote_calls.clear()
        unknown_ver_resp = client.post(
            f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope"
        )
        assert unknown_ver_resp.status_code == status.HTTP_409_CONFLICT
        assert remote_calls == []

        # 3. Record count / byte cap exceeded -> 409, 0 remote calls, existing records preserved.
        pg_schema.execute_sync(sql="DELETE FROM console_scope_intents")
        valid_record_template = {
            "schema_version": 1,
            "project_id": "12345678-1234-4234-8234-1234567890ab",
            "attempt_id": "",
            "status": "UNCERTAIN",
            "stage": "forge_workspace",
            "host_path": str(project_dir),
            "input_digest": "a" * 64,
            "location_id": None,
            "location_revision": None,
            "workspace_id": None,
            "workspace_revision": None,
            "locator": None,
            "orchestration_request_id": None,
            "expected_scope_revision": None,
            "scope_revision": None,
            "generation": None,
            "delete_requested": False,
            "uncertain_reason": "forge_timeout",
            "created_at_ms": 1_700_000_000_000,
            "updated_at_ms": 1_700_000_000_000,
        }
        # Fill 512 records to hit record cap without touching internal constants.
        pg_schema.execute_sync(
            sql=(
                "INSERT INTO console_scope_intents "
                "(project_id, attempt_id, status, updated_at_ms, payload_json) "
                "SELECT '12345678-1234-4234-8234-1234567890ab', "
                "'attempt-' || lpad(i::text, 4, '0'), "
                "'UNCERTAIN', "
                "1700000000000, "
                'replace($1, \'"attempt_id": ""\', '
                "'\"attempt_id\": \"attempt-' || lpad(i::text, 4, '0') || '\"') "
                "FROM generate_series(0, 511) AS s(i)"
            ),
            args=(json.dumps(valid_record_template),),
        )
        remote_calls.clear()
        cap_resp = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert cap_resp.status_code == status.HTTP_409_CONFLICT
        assert remote_calls == []
        # Must NOT delete existing records to make room.
        assert len(_read_scope_intent_rows(pg_schema)) == 512
        # Verify hub_meta stays completely clean of scope_intent:* and scope_alias:* rows.
        stale_hub_rows = pg_schema.fetch_rows_sync(
            sql="SELECT key FROM hub_meta WHERE key LIKE 'scope_%'",
        )
        assert stale_hub_rows == []


def test_authenticated_scope_intents_diagnostics_after_delete_and_pagination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require operator auth, bound page size, and expose deleted project intents."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "diag-repo"
    project_dir.mkdir()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/organization":
            # Project delete reads the project's Organization first; none exists here.
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _PROJECT_UUID, "organization": None, "activity": None},
            )
        return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "down"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        # Unauthenticated or wrong token rejected with 401.
        assert (
            client.get("/diagnostics/console/projects/scope-intents").status_code
            == status.HTTP_401_UNAUTHORIZED
        )
        assert (
            client.get(
                "/diagnostics/console/projects/scope-intents",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == status.HTTP_401_UNAUTHORIZED
        )

        # Create project (best-effort fails -> records UNCERTAIN intent) and ensure once more.
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Diag Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope").status_code
            >= 400
        )

        # Delete project -> must commit delete + tombstone + delete_requested=True atomically.
        deleted = client.delete(f"/diagnostics/console/projects/{_PROJECT_UUID}")
        assert deleted.status_code == status.HTTP_200_OK
        assert deleted.json()["projects"] == []

        # Page size > 100 or unknown query key rejected with 422.
        assert (
            client.get(
                "/diagnostics/console/projects/scope-intents?limit=101",
                headers=auth_headers,
            ).status_code
            == status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        assert (
            client.get(
                "/diagnostics/console/projects/scope-intents?unknown=1",
                headers=auth_headers,
            ).status_code
            == status.HTTP_422_UNPROCESSABLE_CONTENT
        )

        # Authenticated query returns deleted project's intents with bounded pagination.
        page1 = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}&limit=1&offset=0",
            headers=auth_headers,
        )
        assert page1.status_code == status.HTTP_200_OK
        body1 = page1.json()
        assert body1["total_count"] == 2
        assert body1["limit"] == 1
        assert body1["offset"] == 0
        assert body1["has_more"] is True
        assert len(body1["items"]) == 1
        item = body1["items"][0]
        assert item["project_id"] == _PROJECT_UUID
        assert item["project_exists"] is False
        assert item["delete_requested"] is True
        assert item["status"] == "UNCERTAIN"
        assert item["attempt_id"]
        assert item["stage"]
        assert item["uncertain_reason"]


def test_delayed_commit_after_delete_is_not_treated_as_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T2 DB fence rejects a delayed remote commit that completed after project deletion."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "delayed-commit-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "eeee5555ffff66660000111122223333"
    pg_schema = IsolatedPostgresSchema()
    delete_during_register = False

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": {
                            "workspace_id": _PROJECT_UUID,
                            "workspace_revision": 1,
                            "location_id": expected_location_id,
                            "root_path_base64": _b64_nopad(str(resolved_dir)),
                            "root_fingerprint": expected_fingerprint,
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            if delete_during_register:
                _delete_project_directly_in_db(
                    pg_schema,
                    project_id=_PROJECT_UUID,
                    workspace_id=_PROJECT_UUID,
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "locationId": expected_location_id,
                    "locationRevision": 1,
                    "workspaceRevision": 1,
                    "locator": expected_locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_200,
                    "replayed": False,
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "scope": {
                        "workspaceId": _PROJECT_UUID,
                        "locationId": expected_location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 1,
                        "locator": expected_locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": 1_700_000_000_200,
                        "replayed": False,
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        pg_schema,
        GatewayTestClientBuilder()
        .with_database_url(pg_schema.database_url)
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client() as client,
    ):
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Delayed Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        delete_during_register = True
        delayed = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert delayed.status_code == status.HTTP_409_CONFLICT

        diag = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag.status_code == status.HTTP_200_OK
        latest = diag.json()["items"][0]
        assert latest["status"] == "UNCERTAIN"
        assert latest["delete_requested"] is True
        assert latest["uncertain_reason"] == "delayed_commit_after_delete"


def test_forge_unconfirmed_workspace_register_reprobes_and_fails_closed_uncertain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never treat Forge confirmed=false as success; re-probe via location.list + registration_probe."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "forge-unconfirmed-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "ffff6666000011112222333344445555"

    calls: list[str] = []
    orch_register_calls = 0
    probe_visible_after_unconfirmed = False

    ws_obj: JsonObject = {
        "workspace_id": _PROJECT_UUID,
        "workspace_revision": 1,
        "location_id": expected_location_id,
        "root_path_base64": _b64_nopad(str(resolved_dir)),
        "root_fingerprint": expected_fingerprint,
        "created_at_ms": 1_700_000_000_000,
        "updated_at_ms": 1_700_000_000_000,
    }

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal orch_register_calls
        calls.append(request.url.path)
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": ws_obj if probe_visible_after_unconfirmed else None,
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.register":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "status": "committed_but_unconfirmed",
                        "confirmed": False,
                        "workspace": ws_obj,
                        "locator": expected_locator,
                        "reason": "candidate_stale",
                        "recovery_action": "read_back",
                    },
                },
            )
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            orch_register_calls += 1
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Forge Unconfirmed",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        calls.clear()
        orch_register_calls = 0
        resp = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert resp.status_code == status.HTTP_409_CONFLICT
        assert orch_register_calls == 0
        # Must re-read via location.list AND workspace.registration_probe after confirmed=false.
        assert calls == [
            "/api/v1/commands/location.list",
            "/api/v1/commands/workspace.registration_probe",
            "/api/v1/commands/workspace.register",
            "/api/v1/commands/location.list",
            "/api/v1/commands/workspace.registration_probe",
        ]
        diag = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag.status_code == status.HTTP_200_OK
        assert diag.json()["items"][0]["status"] == "UNCERTAIN"
        assert diag.json()["items"][0]["uncertain_reason"] == "forge_unconfirmed"


def test_upsert_best_effort_failure_persists_uncertain_intent_and_zero_open_sessions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Hold 0 DB sessions during upstream HTTP and persist UNCERTAIN intent + structured warning."""
    auth_headers = _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "zero-session-repo"
    project_dir.mkdir()

    open_sessions = 0
    observed_sessions_during_http: list[int] = []
    original_create_session = ConsoleDatabase.create_session

    def handle(_request: httpx.Request) -> httpx.Response:
        observed_sessions_during_http.append(open_sessions)
        return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "forge down"})

    def wrapped_create_session(self: ConsoleDatabase) -> AsyncSession:
        nonlocal open_sessions
        session = original_create_session(self)
        open_sessions += 1
        orig_close = session.close

        async def tracked_close() -> None:
            nonlocal open_sessions
            try:
                await orig_close()
            finally:
                open_sessions -= 1

        session.close = tracked_close  # type: ignore[method-assign]
        return session

    monkeypatch.setattr(ConsoleDatabase, "create_session", wrapped_create_session)

    with (
        caplog.at_level("WARNING"),
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client() as client,
    ):
        resp = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _PROJECT_UUID,
                "display_name": "Zero Session Repo",
                "host_path": str(project_dir),
            },
        )
        assert resp.status_code == status.HTTP_200_OK
        assert set(resp.json()) == {"projects"}
        assert observed_sessions_during_http
        assert observed_sessions_during_http == [0] * len(observed_sessions_during_http)
        assert open_sessions == 0

        diag = client.get(
            f"/diagnostics/console/projects/scope-intents?project_id={_PROJECT_UUID}",
            headers=auth_headers,
        )
        assert diag.status_code == status.HTTP_200_OK
        assert len(diag.json()["items"]) == 1
        assert diag.json()["items"][0]["status"] == "UNCERTAIN"
        assert any(
            "Best-effort project scope provisioning failed" in rec.message for rec in caplog.records
        )


def test_lock_registry_reacquires_in_global_order_when_canonical_id_changes_under_lock() -> None:
    """Release and re-acquire in global sorted order on canonical ID change; enforce retry/wait caps."""

    async def exercise() -> None:
        registry = KeyedProjectLockRegistry(default_max_retries=2, default_timeout_seconds=1.0)
        resolve_step = 0
        observed_calls: list[int] = []

        async def drifting_resolver() -> tuple[str, ...]:
            nonlocal resolve_step
            resolve_step += 1
            observed_calls.append(resolve_step)
            if resolve_step == 1:
                return ("path:/repo", "id:temp-b")
            # Under lock, canonical identity switched to include an adopted alias id:alpha-a < id:temp-b.
            return ("path:/repo", "id:temp-b", "id:alpha-a")

        async with registry.acquire_stable(resolve_keys=drifting_resolver) as held:
            assert held == ("id:alpha-a", "id:temp-b", "path:/repo")
        # 1st attempt: resolve(1) -> acquire -> verify(2) mismatch -> release
        # 2nd attempt: resolve(3) -> acquire -> verify(4) match -> yield!
        assert observed_calls == [1, 2, 3, 4]
        assert registry.active_key_count() == 0

        # Continuous canonical drift exceeds max_retries and fails with 409 Conflict.
        drift_counter = 0

        async def endlessly_drifting() -> tuple[str, ...]:
            nonlocal drift_counter
            drift_counter += 1
            return (f"id:proj-{drift_counter}",)

        with pytest.raises(HTTPException) as retry_exc:
            async with registry.acquire_stable(resolve_keys=endlessly_drifting, max_retries=2):
                pass
        assert retry_exc.value.status_code == status.HTTP_409_CONFLICT
        assert registry.active_key_count() == 0

        # Contended lock exceeds bounded wait timeout and fails with 409 Conflict.
        async with registry.acquire_ordered(keys=("id:contended",)):
            with pytest.raises(HTTPException) as timeout_exc:
                async with registry.acquire_ordered(
                    keys=("id:contended",),
                    timeout_seconds=0.03,
                ):
                    pass
            assert timeout_exc.value.status_code == status.HTTP_409_CONFLICT
        assert registry.active_key_count() == 0

    asyncio.run(exercise())


def test_intent_commit_failure_sends_zero_remote_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When pre-mutation IN_FLIGHT intent commit fails, send zero remote Forge/Orchestration calls."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "commit-fail-repo"
    project_dir.mkdir()
    remote_calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        remote_calls.append(request.url.path)
        return httpx.Response(status.HTTP_200_OK, json={})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Commit Fail Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        remote_calls.clear()

        original_commit = AsyncSession.commit

        async def failing_commit(self: AsyncSession) -> None:
            raise OperationalError("COMMIT", {}, Exception("disk full"))

        monkeypatch.setattr(AsyncSession, "commit", failing_commit)
        try:
            resp = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
            assert resp.status_code == status.HTTP_409_CONFLICT
            assert remote_calls == []
        finally:
            monkeypatch.setattr(AsyncSession, "commit", original_commit)


def test_forge_5_field_mismatch_fails_closed_and_timeout_readback_recovers_uncertain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject confirmed=true Forge response on 5-field mismatch and recover timeout via readback."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "forge-five-field-repo"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    expected_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    expected_locator = f"hf1:{expected_location_id}:1:{_b64_nopad(resolved_dir.name)}"
    expected_fingerprint = "00001111222233334444555566667777"

    mode = "bad_fingerprint"
    timed_out_once = False
    orch_register_calls = 0

    valid_ws: JsonObject = {
        "workspace_id": _PROJECT_UUID,
        "workspace_revision": 1,
        "location_id": expected_location_id,
        "root_path_base64": _b64_nopad(str(resolved_dir)),
        "root_fingerprint": expected_fingerprint,
        "created_at_ms": 1_700_000_000_000,
        "updated_at_ms": 1_700_000_000_000,
    }

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal timed_out_once, orch_register_calls
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": expected_location_id,
                                "display_name": "Root",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            ws_val: JsonValue = valid_ws if (mode == "timeout_recover" and timed_out_once) else None
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": expected_locator,
                        "root_fingerprint": expected_fingerprint,
                        "workspace": ws_val,
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.register":
            assert isinstance(body, dict)
            if mode == "timeout_recover":
                timed_out_once = True
                raise httpx.ReadTimeout("forge register timed out", request=request)
            mismatched_ws = dict(valid_ws)
            mismatched_ws["root_fingerprint"] = "ffffffffffffffffffffffffffffffff"
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "status": "confirmed",
                        "confirmed": True,
                        "workspace": mismatched_ws,
                        "locator": expected_locator,
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[])
        if request.method == "POST" and request.url.path == "/internal/v1/workspaces/scopes":
            orch_register_calls += 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "locationId": expected_location_id,
                    "locationRevision": 1,
                    "workspaceRevision": 1,
                    "locator": expected_locator,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_200,
                    "replayed": False,
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "workspaceId": _PROJECT_UUID,
                    "scope": {
                        "workspaceId": _PROJECT_UUID,
                        "locationId": expected_location_id,
                        "locationRevision": 1,
                        "workspaceRevision": 1,
                        "locator": expected_locator,
                        "active": True,
                        "revision": 1,
                        "generation": 1,
                        "updatedAtMs": 1_700_000_000_200,
                        "replayed": False,
                    },
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    # Keep unused import warning clean by verifying module constant is intact.
    assert console_project_scope_app.SCOPE_INTENT_MAX_RECORDS == 512

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Five Field Repo",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        orch_register_calls = 0
        bad = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert bad.status_code == status.HTTP_409_CONFLICT
        assert orch_register_calls == 0

        # Now timeout on workspace.register -> Gateway re-reads via location.list + registration_probe
        # and confirms all 5 fields before registering Orchestration scope.
        mode = "timeout_recover"
        recovered = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert recovered.status_code == status.HTTP_200_OK
        assert orch_register_calls == 1


def test_disabled_parent_location_reuses_verified_enabled_location_or_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When parent location is disabled, adopt a verified enabled-location workspace or 409."""
    _setup_operator_auth(tmp_path, monkeypatch)
    project_dir = tmp_path / "workspace-root"
    project_dir.mkdir()
    resolved_dir = project_dir.resolve(strict=True)
    parent_location_id = str(
        uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}")
    )
    self_location_id = str(uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir}"))
    existing_locator = f"hf1:{self_location_id}:1:{_b64_nopad('.')}"
    fingerprint = "1234abcd5678ef001234abcd5678ef00"
    inventory_entries: list[JsonObject] = [
        {
            "status": "registered",
            "locator": existing_locator,
            "display_name": "workspace-root",
            "workspace": {
                "workspace_id": _PROJECT_UUID,
                "workspace_revision": 1,
                "location_id": self_location_id,
                "root_path_base64": _b64_nopad(str(resolved_dir)),
                "root_fingerprint": fingerprint,
                "created_at_ms": 1_700_000_000_000,
                "updated_at_ms": 1_700_000_000_000,
            },
        }
    ]
    location_register_calls = 0
    orch_scope: JsonObject = {
        "workspaceId": _PROJECT_UUID,
        "locationId": self_location_id,
        "locationRevision": 1,
        "workspaceRevision": 1,
        "locator": existing_locator,
        "active": True,
        "revision": 1,
        "generation": 1,
        "updatedAtMs": 1_700_000_000_100,
        "replayed": False,
    }

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal location_register_calls
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        if request.url.path == "/api/v1/commands/location.list":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": parent_location_id,
                                "display_name": "Disabled Parent",
                                "revision": 2,
                                "state": "disabled",
                            },
                            {
                                "location_id": self_location_id,
                                "display_name": "Self Root",
                                "revision": 1,
                                "state": "enabled",
                            },
                        ]
                    },
                },
            )
        if request.url.path == "/api/v1/commands/location.register":
            location_register_calls += 1
            return httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR, json={"detail": "unused"})
        if request.url.path == "/api/v1/commands/workspace.inventory":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "location_id": self_location_id,
                        "location_revision": 1,
                        "entries": inventory_entries,
                    },
                },
            )
        if request.url.path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "forge_api": 1,
                    "request_id": body["request_id"],
                    "ok": True,
                    "result": {
                        "locator": existing_locator,
                        "root_fingerprint": fingerprint,
                        "workspace": {
                            "workspace_id": _PROJECT_UUID,
                            "workspace_revision": 1,
                            "location_id": self_location_id,
                            "root_path_base64": _b64_nopad(str(resolved_dir)),
                            "root_fingerprint": fingerprint,
                            "created_at_ms": 1_700_000_000_000,
                            "updated_at_ms": 1_700_000_000_000,
                        },
                        "observation": "current_state_not_historical_receipt",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/internal/v1/workspaces/scopes":
            return httpx.Response(status.HTTP_200_OK, json=[orch_scope])
        if (
            request.method == "GET"
            and request.url.path == f"/internal/v1/workspaces/{_PROJECT_UUID}/scopes"
        ):
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _PROJECT_UUID, "scope": orch_scope},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handle)
        .build_client()
    ) as client:
        assert (
            client.post(
                "/diagnostics/console/projects",
                json={
                    "project_id": _PROJECT_UUID,
                    "display_name": "Root Project",
                    "host_path": str(project_dir),
                },
            ).status_code
            == status.HTTP_200_OK
        )
        ensured = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert ensured.status_code == status.HTTP_200_OK, ensured.text
        ensured_body = ensured.json()
        assert ensured_body["locationId"] == self_location_id
        assert ensured_body["locator"] == existing_locator
        assert location_register_calls == 0

        # Without a verified registration under an enabled location, disabled parent fails closed.
        inventory_entries.clear()
        refused = client.post(f"/diagnostics/console/projects/{_PROJECT_UUID}/ensure-scope")
        assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
        assert "disabled" in refused.json()["detail"].lower()
        assert location_register_calls == 0
