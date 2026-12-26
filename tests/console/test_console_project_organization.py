"""Contract tests for the Organization that lives inside a Console project (project-first P1)."""

import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
import pytest
from fastapi import Request, status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.bootstrap_providers import _forwarded_authorization
from app.shared.settings_modules.gateway_settings import LocalAuthDirectory
from app.shared.types.json_contract import decode_json
from tests.console.test_console_project_scope import _b64_nopad, _setup_operator_auth
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema, SqlScalar

_PROJECT_ID = "5b1c3f0e-2a4d-4e6f-8a9b-0c1d2e3f4a5b"
_OTHER_WORKSPACE_ID = "6c2d4a1f-3b5e-4f7a-9b0c-1d2e3f4a5b6c"
_ORGANIZATION_ID = "7d3e5b2a-4c6f-4a8b-8c1d-2e3f4a5b6c7d"
_OTHER_ORGANIZATION_ID = "8e4f6c3b-5d7a-4b9c-9d2e-3f4a5b6c7d8f"
_OTHER_ADOPTED_WORKSPACE_ID = "9f5a7d4c-6e8b-4c0d-8e3f-4a5b6c7d8e9f"
_B2_PATH = f"/internal/v1/workspaces/{_PROJECT_ID}/organization"
_B2_LIST_PATH = f"/internal/v1/workspaces/{_PROJECT_ID}/organizations"
_ARCHIVE_PATH = f"/internal/v1/organizations/{_ORGANIZATION_ID}/archive"
_PROJECTS = "/diagnostics/console/projects"
_IDLE: dict[str, JsonValue] = {
    "runningRuns": 0,
    "openMissions": 0,
    "openGovernance": 0,
    "dispatchedTurns": 0,
}


def _organization(
    *,
    state: str,
    workspace_id: str = _PROJECT_ID,
    organization_id: str = _ORGANIZATION_ID,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organizationId": organization_id,
        "displayName": "Project Org",
        "purpose": "",
        "state": state,
        "revision": 1,
        "orchestrator": {
            "profileId": "8e4f6c3b-5d7a-4b9c-9d2e-3f4a5b6c7d8e",
            "participationId": "9f5a7d4c-6e8b-4c0d-8e3f-4a5b6c7d8e9f",
            "displayName": None,
        },
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "workspaceId": workspace_id,
    }
    return result


def _register_project(client: TestClient, host_path: Path, project_id: str = _PROJECT_ID) -> None:
    """Register the project; its best-effort scope provisioning fails against the mock."""
    host_path.mkdir(exist_ok=True)
    registered = client.post(
        _PROJECTS,
        json={"project_id": project_id, "display_name": "Repo", "host_path": str(host_path)},
    )
    assert registered.status_code == status.HTTP_200_OK, registered.text


def _listed_ids(client: TestClient) -> list[str]:
    return sorted(item["project_id"] for item in client.get(_PROJECTS).json()["projects"])


def _project_delete_state(
    pg_schema: IsolatedPostgresSchema,
) -> dict[str, list[tuple[SqlScalar, ...]]]:
    """Capture project, workspace tombstone, and intent state around guarded refusals."""
    result = {
        "projects": pg_schema.fetch_rows_sync(
            sql=(
                "SELECT project_id, adopted_workspace_id, display_name, host_path "
                "FROM console_projects ORDER BY project_id"
            )
        ),
        "workspace_metadata": pg_schema.fetch_rows_sync(
            sql=(
                "SELECT item_id FROM console_item_metadata "
                "WHERE item_kind = 'workspace' ORDER BY item_id"
            )
        ),
        "intents": pg_schema.fetch_rows_sync(
            sql=(
                "SELECT project_id, attempt_id, status, payload_json "
                "FROM console_scope_intents ORDER BY project_id, attempt_id"
            )
        ),
    }
    return result


def _guarded_delete_payload(
    *,
    project_id: str,
    workspace_id: str,
    display_name: str,
    host_path: Path,
) -> dict[str, JsonValue]:
    """Build the exact typed request consumed by new guarded-delete clients."""
    result: dict[str, JsonValue] = {
        "project_ids": [project_id],
        "expected_project": {
            "project_id": project_id,
            "workspace_id": workspace_id,
            "display_name": display_name,
            "host_path": str(host_path),
        },
    }
    return result


def _workspace_org_entry(
    workspace_id: str,
    organization_id: str,
    *,
    activity: dict[str, JsonValue] = _IDLE,
    latest_work_title: str = "Project Org",
    has_active_work: bool = False,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organization": _organization(
            state="ACTIVE", workspace_id=workspace_id, organization_id=organization_id
        ),
        "activity": activity,
        "latestWorkTitle": latest_work_title,
        "hasActiveWork": has_active_work,
        "activeTeamCount": 1,
        "totalMemberCount": 2,
    }
    return result


def _workspace_orgs_read(
    workspace_id: str,
    *entries: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "workspaceId": workspace_id,
        "organizations": list(entries),
    }
    return result


def test_project_delete_refuses_a_busy_organization_and_archives_an_idle_one_first(
    tmp_path: Path,
) -> None:
    activity: dict[str, JsonValue] = {
        "runningRuns": 1,
        "openMissions": 0,
        "openGovernance": 2,
        "dispatchedTurns": 0,
    }
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == _B2_LIST_PATH:
            calls.append((request.method, path))
            reply = _workspace_orgs_read(
                _PROJECT_ID,
                _workspace_org_entry(
                    _PROJECT_ID, _ORGANIZATION_ID, activity=activity, has_active_work=True
                ),
            )
            return httpx.Response(status.HTTP_200_OK, json=reply)
        if path == _ARCHIVE_PATH:
            calls.append((request.method, path))
            body = decode_json(request.content)
            assert isinstance(body, dict) and set(body) == {"requestId"}
            archived: dict[str, JsonValue] = {
                "organization": _organization(state="ARCHIVED"),
                "replayed": False,
            }
            return httpx.Response(status.HTTP_200_OK, json=archived)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        _register_project(client, tmp_path)

        # Multi-org read route returns active organizations with activity & live metadata
        listed_orgs = client.get(f"/orchestrations/projects/{_PROJECT_ID}/organizations")
        assert listed_orgs.status_code == status.HTTP_200_OK, listed_orgs.text
        orgs_body = listed_orgs.json()
        assert orgs_body["projectId"] == _PROJECT_ID
        assert orgs_body["workspaceId"] == _PROJECT_ID
        assert len(orgs_body["organizations"]) == 1
        assert orgs_body["organizations"][0]["latestWorkTitle"] == "Project Org"
        assert orgs_body["organizations"][0]["hasActiveWork"] is True
        calls.clear()

        refused = client.delete(f"{_PROJECTS}/{_PROJECT_ID}")
        assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
        refusal = refused.json()
        assert (refusal["code"], refusal["retryable"]) == ("PROJECT_ORGANIZATION_BUSY", False)
        assert "runningRuns=1" in refusal["message"]
        assert "openGovernance=2" in refusal["message"]
        listed = client.get(_PROJECTS).json()["projects"]
        assert [item["project_id"] for item in listed] == [_PROJECT_ID]
        assert calls == [("GET", _B2_LIST_PATH)]

        activity.update(runningRuns=0, openGovernance=0)
        deleted = client.delete(f"{_PROJECTS}/{_PROJECT_ID}")
        assert deleted.status_code == status.HTTP_200_OK, deleted.text
        assert deleted.json()["projects"] == []
        assert calls[1:] == [("GET", _B2_LIST_PATH), ("POST", _ARCHIVE_PATH)]


def test_project_organization_read_fails_closed_on_a_malformed_backend_body(
    tmp_path: Path,
) -> None:
    activity: dict[str, JsonValue] = {
        "runningRuns": 0,
        "openMissions": 0,
        "openGovernance": 0,
        "dispatchedTurns": 0,
    }
    broken_replies: dict[str, dict[str, JsonValue]] = {
        "activity_without_organization": {
            "workspaceId": _PROJECT_ID,
            "organization": None,
            "activity": activity,
        },
        "organization_of_another_workspace": {
            "workspaceId": _PROJECT_ID,
            "organization": _organization(state="ACTIVE", workspace_id=_OTHER_WORKSPACE_ID),
            "activity": activity,
        },
        "archived_organization": {
            "workspaceId": _PROJECT_ID,
            "organization": _organization(state="ARCHIVED"),
            "activity": activity,
        },
    }
    served: list[dict[str, JsonValue]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _B2_PATH:
            return httpx.Response(status.HTTP_200_OK, json=served[-1])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        _register_project(client, tmp_path)
        for label, reply in broken_replies.items():
            served.append(reply)
            response = client.get(f"/orchestrations/projects/{_PROJECT_ID}/organization")
            assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
            assert response.json()["code"] == "orchestration_invalid_payload", label


def test_project_delete_fails_closed_when_the_organization_read_fails(tmp_path: Path) -> None:
    replies: list[tuple[int, JsonValue]] = [
        (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"code": "ORCHESTRATION_UNAVAILABLE", "message": "down", "retryable": True},
        ),
        (status.HTTP_200_OK, {"workspaceId": _PROJECT_ID}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _B2_LIST_PATH:
            reply_status, reply = replies[0]
            return httpx.Response(reply_status, json=reply)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        _register_project(client, tmp_path / "repo")
        for expected in (status.HTTP_503_SERVICE_UNAVAILABLE, status.HTTP_502_BAD_GATEWAY):
            refused = client.delete(f"{_PROJECTS}/{_PROJECT_ID}")
            assert refused.status_code == expected, refused.text
            assert _listed_ids(client) == [_PROJECT_ID]
            replies.pop(0)


def test_batch_delete_with_one_busy_project_archives_and_deletes_nothing(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []
    busy = _workspace_orgs_read(
        _PROJECT_ID,
        _workspace_org_entry(_PROJECT_ID, _ORGANIZATION_ID, activity={**_IDLE, "openMissions": 1}),
    )
    reads = {
        f"/internal/v1/workspaces/{_PROJECT_ID}/organizations": busy,
        f"/internal/v1/workspaces/{_OTHER_WORKSPACE_ID}/organizations": _workspace_orgs_read(
            _OTHER_WORKSPACE_ID,
            _workspace_org_entry(_OTHER_WORKSPACE_ID, _OTHER_ORGANIZATION_ID),
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path in reads:
            return httpx.Response(status.HTTP_200_OK, json=reads[request.url.path])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with GatewayTestClientBuilder().with_handler(handler).build_client() as client:
        _register_project(client, tmp_path / "busy")
        _register_project(client, tmp_path / "idle", _OTHER_WORKSPACE_ID)
        calls.clear()
        refused = client.post(
            f"{_PROJECTS}/batch-delete",
            json={"project_ids": [_PROJECT_ID, _OTHER_WORKSPACE_ID]},
        )
        assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
        assert refused.json()["code"] == "PROJECT_ORGANIZATION_BUSY"
        assert not [path for method, path in calls if method == "POST"]
        assert _listed_ids(client) == sorted([_PROJECT_ID, _OTHER_WORKSPACE_ID])


def test_guarded_batch_delete_rejects_stale_snapshot_before_any_side_effect(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    repo = tmp_path / "repo"
    stale_host_path = tmp_path / "old-repo"
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            calls.clear()
            state_before = _project_delete_state(pg_schema)
            stale_requests = [
                _guarded_delete_payload(
                    project_id=_OTHER_WORKSPACE_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
                _guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_OTHER_WORKSPACE_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
                _guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Renamed Repo",
                    host_path=repo,
                ),
                _guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Repo",
                    host_path=stale_host_path,
                ),
            ]
            for payload in stale_requests:
                refused = client.post(f"{_PROJECTS}/batch-delete", json=payload)
                assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
                assert refused.json()["code"] == "PROJECT_DELETE_TARGET_CHANGED"
                assert _project_delete_state(pg_schema) == state_before
                assert _listed_ids(client) == [_PROJECT_ID]
            assert calls == []
            assert repo.is_dir()


def test_guarded_batch_delete_malformed_guard_never_falls_back_to_legacy(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    repo = tmp_path / "repo"
    expected = {
        "project_id": _PROJECT_ID,
        "workspace_id": _PROJECT_ID,
        "display_name": "Repo",
        "host_path": str(repo),
    }
    malformed_requests: list[dict[str, JsonValue]] = [
        {"project_ids": [_PROJECT_ID], "expected_project": None},
        {
            "project_ids": [_PROJECT_ID],
            "expected_project": {
                key: value for key, value in expected.items() if key != "host_path"
            },
        },
        {
            "project_ids": [_PROJECT_ID],
            "expected_project": {**expected, "unexpected": "field"},
        },
        {
            "project_ids": [_PROJECT_ID, _OTHER_WORKSPACE_ID],
            "expected_project": expected,
        },
        {
            "project_ids": [_PROJECT_ID],
            "expected_project": expected,
            "unexpected": "field",
        },
    ]
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            calls.clear()
            state_before = _project_delete_state(pg_schema)
            for payload in malformed_requests:
                refused = client.post(f"{_PROJECTS}/batch-delete", json=payload)
                assert refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, refused.text
                assert _project_delete_state(pg_schema) == state_before
                assert _listed_ids(client) == [_PROJECT_ID]
            assert calls == []
            assert repo.is_dir()


def test_guarded_batch_delete_rejects_historical_alias_to_another_listed_workspace(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    repo = tmp_path / "repo"
    other_repo = tmp_path / "other-repo"
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            _register_project(client, other_repo, _OTHER_WORKSPACE_ID)
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_OTHER_ADOPTED_WORKSPACE_ID, _OTHER_WORKSPACE_ID),
            )
            prior_intent = {
                "schema_version": 1,
                "project_id": _PROJECT_ID,
                "attempt_id": "prior-workspace-alias",
                "status": "UNCERTAIN",
                "stage": "forge_workspace",
                "host_path": str(repo),
                "input_digest": "a" * 64,
                "location_id": None,
                "location_revision": None,
                "workspace_id": _OTHER_ADOPTED_WORKSPACE_ID,
                "workspace_revision": 1,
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
            pg_schema.execute_sync(
                sql=(
                    "INSERT INTO console_scope_intents "
                    "(project_id, attempt_id, status, updated_at_ms, payload_json) "
                    "VALUES ($1, $2, $3, $4, $5)"
                ),
                args=(
                    _PROJECT_ID,
                    "prior-workspace-alias",
                    "UNCERTAIN",
                    1_700_000_000_000,
                    json.dumps(prior_intent),
                ),
            )
            calls.clear()
            state_before = _project_delete_state(pg_schema)
            refused = client.post(
                f"{_PROJECTS}/batch-delete",
                json=_guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
            )
            assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
            assert refused.json()["code"] == "PROJECT_DELETE_SHARED_WORKSPACE"
            assert calls == []
            assert _project_delete_state(pg_schema) == state_before
            assert _listed_ids(client) == sorted([_PROJECT_ID, _OTHER_WORKSPACE_ID])
            assert repo.is_dir() and other_repo.is_dir()

            # The old association stays outside the user's confirmation even after
            # the other project moves away. No earlier workspace may be touched.
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = NULL WHERE project_id = $1",
                args=(_OTHER_WORKSPACE_ID,),
            )
            after_move = _project_delete_state(pg_schema)
            refused = client.post(
                f"{_PROJECTS}/batch-delete",
                json=_guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
            )
            assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
            assert refused.json()["code"] == "PROJECT_DELETE_TARGET_CHANGED"
            assert calls == []
            assert _project_delete_state(pg_schema) == after_move


def test_guarded_delete_does_not_archive_an_org_on_a_former_project_root(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/organizations"):
            workspace_id = request.url.path.split("/")[4]
            return httpx.Response(
                status.HTTP_200_OK,
                json=_workspace_orgs_read(
                    workspace_id, _workspace_org_entry(workspace_id, _ORGANIZATION_ID)
                ),
            )
        calls.append(request.method)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "unexpected"})

    repo = tmp_path / "repo"
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_OTHER_ADOPTED_WORKSPACE_ID, _PROJECT_ID),
            )
            calls.clear()
            before = _project_delete_state(pg_schema)
            refused = client.post(
                f"{_PROJECTS}/batch-delete",
                json=_guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_OTHER_ADOPTED_WORKSPACE_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
            )
            assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
            assert refused.json()["code"] == "PROJECT_DELETE_TARGET_CHANGED"
            assert not calls
            assert _project_delete_state(pg_schema) == before


def test_guarded_delete_archives_adopted_workspace_org_when_former_root_has_none(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []
    adopted_read_path = f"/internal/v1/workspaces/{_OTHER_ADOPTED_WORKSPACE_ID}/organizations"
    adopted_archive_path = f"/internal/v1/organizations/{_OTHER_ORGANIZATION_ID}/archive"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((request.method, path))
        if request.method == "GET" and path == _B2_LIST_PATH:
            return httpx.Response(
                status.HTTP_200_OK,
                json=_workspace_orgs_read(_PROJECT_ID),
            )
        if request.method == "GET" and path == adopted_read_path:
            return httpx.Response(
                status.HTTP_200_OK,
                json=_workspace_orgs_read(
                    _OTHER_ADOPTED_WORKSPACE_ID,
                    _workspace_org_entry(_OTHER_ADOPTED_WORKSPACE_ID, _OTHER_ORGANIZATION_ID),
                ),
            )
        if request.method == "POST" and path == adopted_archive_path:
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organization": _organization(
                        state="ARCHIVED",
                        workspace_id=_OTHER_ADOPTED_WORKSPACE_ID,
                        organization_id=_OTHER_ORGANIZATION_ID,
                    ),
                    "replayed": False,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    repo = tmp_path / "repo"
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_OTHER_ADOPTED_WORKSPACE_ID, _PROJECT_ID),
            )
            calls.clear()
            deleted = client.post(
                f"{_PROJECTS}/batch-delete",
                json=_guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_OTHER_ADOPTED_WORKSPACE_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
            )
            assert deleted.status_code == status.HTTP_200_OK, deleted.text
            body = deleted.json()
            assert body["projects"] == []
            assert "hidden_workspace_ids" not in body
            assert calls[:3] == [
                ("GET", _B2_LIST_PATH),
                ("GET", adopted_read_path),
                ("POST", adopted_archive_path),
            ]
            assert repo.is_dir()


def test_guarded_batch_delete_archives_and_removes_only_the_exact_project(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((request.method, path))
        if path == _B2_LIST_PATH:
            return httpx.Response(
                status.HTTP_200_OK,
                json=_workspace_orgs_read(
                    _PROJECT_ID,
                    _workspace_org_entry(_PROJECT_ID, _ORGANIZATION_ID),
                ),
            )
        if path == _ARCHIVE_PATH:
            return httpx.Response(
                status.HTTP_200_OK,
                json={"organization": _organization(state="ARCHIVED"), "replayed": False},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    repo = tmp_path / "repo"
    other_repo = tmp_path / "other-repo"
    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, repo)
            _register_project(client, other_repo, _OTHER_WORKSPACE_ID)
            calls.clear()
            deleted = client.post(
                f"{_PROJECTS}/batch-delete",
                json=_guarded_delete_payload(
                    project_id=_PROJECT_ID,
                    workspace_id=_PROJECT_ID,
                    display_name="Repo",
                    host_path=repo,
                ),
            )
            assert deleted.status_code == status.HTTP_200_OK, deleted.text
            body = deleted.json()
            assert [item["project_id"] for item in body["projects"]] == [_OTHER_WORKSPACE_ID]
            assert "hidden_workspace_ids" not in body
            assert calls == [("GET", _B2_LIST_PATH), ("POST", _ARCHIVE_PATH)]
            assert _listed_ids(client) == [_OTHER_WORKSPACE_ID]
            assert repo.is_dir() and other_repo.is_dir()


@pytest.mark.parametrize(
    ("archive_code", "expected_status"),
    [
        ("ORGANIZATION_ARCHIVED", status.HTTP_200_OK),
        ("ORGANIZATION_BUSY", status.HTTP_409_CONFLICT),
    ],
)
def test_project_delete_follows_the_archive_rejection(
    tmp_path: Path, archive_code: str, expected_status: int
) -> None:
    routes = {
        ("GET", _B2_LIST_PATH): (
            status.HTTP_200_OK,
            _workspace_orgs_read(_PROJECT_ID, _workspace_org_entry(_PROJECT_ID, _ORGANIZATION_ID)),
        ),
        ("POST", _ARCHIVE_PATH): (
            status.HTTP_409_CONFLICT,
            {"code": archive_code, "message": "archive refused", "retryable": False},
        ),
    }
    with (
        GatewayTestClientBuilder().with_route_table(routes, on_match=None).build_client() as client
    ):
        _register_project(client, tmp_path / "repo")
        deleted = client.delete(f"{_PROJECTS}/{_PROJECT_ID}")
        assert deleted.status_code == expected_status, deleted.text
        if expected_status == status.HTTP_409_CONFLICT:
            assert deleted.json()["code"] == "PROJECT_ORGANIZATION_BUSY"
            assert _listed_ids(client) == [_PROJECT_ID]
        else:
            assert _listed_ids(client) == []


def test_deleting_a_copied_project_keeps_the_original_projects_organization(
    tmp_path: Path,
) -> None:
    """A copy adopted the original's workspace; deleting the copy must not touch W."""
    workspace_paths = (_B2_LIST_PATH, _ARCHIVE_PATH)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if path.startswith("/internal/v1/workspaces/") and path.endswith("/organizations"):
            workspace_id = path.split("/")[4]
            return httpx.Response(status.HTTP_200_OK, json=_workspace_orgs_read(workspace_id))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with IsolatedPostgresSchema() as pg_schema:
        builder = GatewayTestClientBuilder().with_database_url(pg_schema.database_url)
        with builder.with_handler(handler).build_client() as client:
            _register_project(client, tmp_path / "original")
            _register_project(client, tmp_path / "copy", _OTHER_WORKSPACE_ID)
            pg_schema.execute_sync(
                sql="UPDATE console_projects SET adopted_workspace_id = $1 WHERE project_id = $2",
                args=(_PROJECT_ID, _OTHER_WORKSPACE_ID),
            )
            deleted = client.delete(f"{_PROJECTS}/{_OTHER_WORKSPACE_ID}")
            assert deleted.status_code == status.HTTP_200_OK, deleted.text
            assert not [path for path in calls if path in workspace_paths]
            assert _listed_ids(client) == [_PROJECT_ID]


def test_project_organization_create_refuses_a_workspace_shared_with_another_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copy whose scope resolves to the original's workspace cannot own an Organization."""
    _setup_operator_auth(tmp_path, monkeypatch)
    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    resolved_dir = copy_dir.resolve(strict=True)
    location_id = str(uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_dir.parent}"))
    locator = f"hf1:{location_id}:1:{_b64_nopad(resolved_dir.name)}"
    forge_up = {"value": False}
    scope: dict[str, JsonValue] = {
        "workspaceId": _PROJECT_ID,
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
    created: list[str] = []

    def forge_reply(body: JsonValue, result: dict[str, JsonValue]) -> httpx.Response:
        assert isinstance(body, dict)
        envelope = {"forge_api": 1, "request_id": body["request_id"], "ok": True, "result": result}
        return httpx.Response(status.HTTP_200_OK, json=envelope)

    def handler(request: httpx.Request) -> httpx.Response:
        body = decode_json(request.content) if request.content else None
        path = request.url.path
        if path.startswith("/api/v1/commands/") and not forge_up["value"]:
            return httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"detail": "down"})
        if path == "/api/v1/commands/location.list":
            entry = {"location_id": location_id, "display_name": "Root", "revision": 1}
            return forge_reply(body, {"entries": [{**entry, "state": "enabled"}]})
        if path == "/api/v1/commands/workspace.registration_probe":
            workspace: dict[str, JsonValue] = {
                "workspace_id": _PROJECT_ID,
                "workspace_revision": 2,
                "location_id": location_id,
                "root_path_base64": _b64_nopad(str(resolved_dir)),
                "root_fingerprint": "c" * 32,
                "created_at_ms": 1_700_000_000_000,
                "updated_at_ms": 1_700_000_000_000,
            }
            return forge_reply(
                body,
                {
                    "locator": locator,
                    "root_fingerprint": "c" * 32,
                    "workspace": workspace,
                    "observation": "current_state_not_historical_receipt",
                },
            )
        if path == "/internal/v1/workspaces/scopes":
            reply: JsonValue = [] if request.method == "GET" else scope
            return httpx.Response(status.HTTP_200_OK, json=reply)
        if path == f"/internal/v1/workspaces/{_PROJECT_ID}/scopes":
            return httpx.Response(
                status.HTTP_200_OK, json={"workspaceId": _PROJECT_ID, "scope": scope}
            )
        if path == "/internal/v1/organizations/create":
            created.append(path)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handler)
        .build_client() as client
    ):
        _register_project(client, tmp_path / "original")
        forge_up["value"] = True
        _register_project(client, copy_dir, _OTHER_WORKSPACE_ID)
        copy_item = next(
            item
            for item in client.get(_PROJECTS).json()["projects"]
            if item["project_id"] == _OTHER_WORKSPACE_ID
        )
        assert copy_item["workspace_id"] == _PROJECT_ID
        refused = client.post(
            f"/orchestrations/projects/{_OTHER_WORKSPACE_ID}/organization/create",
            json={
                "requestId": "8b9c0d1e-2f3a-4b4c-9d5e-6f7a8b9c0d1e",
                "organizationId": _ORGANIZATION_ID,
                "displayName": "Copy Org",
                "purpose": "",
                "orchestratorProfileId": "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c",
            },
        )
        assert refused.status_code == status.HTTP_409_CONFLICT, refused.text
        assert refused.json()["code"] == "PROJECT_WORKSPACE_SHARED"
        assert created == []


def test_forge_credential_on_orchestrations_paths_is_never_the_orchestration_bearer(
    tmp_path: Path,
) -> None:
    """G2 calls Forge from an /orchestrations/ path, where Authorization is the operator bearer."""
    (tmp_path / "forge-api.token").write_text("forge-token", encoding="utf-8")

    def forge_credential(extra: list[tuple[bytes, bytes]]) -> str | None:
        request = Request(
            scope={
                "type": "http",
                "method": "POST",
                "path": f"/orchestrations/projects/{_PROJECT_ID}/organization/create",
                "headers": [
                    (b"host", b"127.0.0.1"),
                    (b"authorization", b"Bearer operator-token"),
                    *extra,
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 7979),
                "scheme": "http",
                "query_string": b"",
            }
        )
        return _forwarded_authorization(
            request=request,
            mixed_header_name="x-forge-authorization",
            local_auth=LocalAuthDirectory(mode="directory", directory=tmp_path),
        )

    assert forge_credential([]) == "Bearer forge-token"
    assert forge_credential([(b"x-forge-authorization", b"Bearer caller")]) == "Bearer caller"


def test_project_delete_removes_orphan_forge_location_but_keeps_shared_location(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Deleting a project removes its Forge Location via list_only iff no sibling project shares it."""
    _setup_operator_auth(tmp_path, monkeypatch)
    sibling_parent = tmp_path / "shared-root"
    repo_a = sibling_parent / "repo-a"
    repo_b = sibling_parent / "repo-b"
    repo_a.mkdir(parents=True)
    repo_b.mkdir(parents=True)
    resolved_a = repo_a.resolve(strict=True)
    resolved_b = repo_b.resolve(strict=True)
    location_id = str(uuid5(NAMESPACE_URL, f"heterarchy-console-location:{resolved_a.parent}"))
    removed_locations: list[dict[str, JsonValue]] = []

    def forge_reply(body: JsonValue, result: dict[str, JsonValue]) -> httpx.Response:
        assert isinstance(body, dict)
        return httpx.Response(
            status.HTTP_200_OK,
            json={"forge_api": 1, "request_id": body["request_id"], "ok": True, "result": result},
        )

    def handler(request: httpx.Request) -> httpx.Response:
        body = decode_json(request.content) if request.content else None
        path = request.url.path
        if path == "/api/v1/commands/location.list":
            entry = {"location_id": location_id, "display_name": "SharedRoot", "revision": 1}
            return forge_reply(body, {"entries": [{**entry, "state": "enabled"}]})
        if path == "/api/v1/commands/workspace.registration_probe":
            assert isinstance(body, dict)
            payload = body.get("payload")
            assert isinstance(payload, dict)
            locator_raw = str(payload.get("locator", ""))
            is_a = locator_raw.endswith(_b64_nopad(resolved_a.name))
            ws_id = _PROJECT_ID if is_a else _OTHER_WORKSPACE_ID
            root_path = resolved_a if is_a else resolved_b
            return forge_reply(
                body,
                {
                    "locator": locator_raw,
                    "root_fingerprint": ("a" if is_a else "b") * 32,
                    "workspace": {
                        "workspace_id": ws_id,
                        "workspace_revision": 1,
                        "location_id": location_id,
                        "root_path_base64": _b64_nopad(str(root_path)),
                        "root_fingerprint": ("a" if is_a else "b") * 32,
                        "created_at_ms": 1_700_000_000_000,
                        "updated_at_ms": 1_700_000_000_000,
                    },
                    "observation": "current_state_not_historical_receipt",
                },
            )
        if path == "/api/v1/commands/location.remove":
            assert isinstance(body, dict)
            payload = body.get("payload")
            assert isinstance(payload, dict)
            removed_locations.append(payload)
            return forge_reply(
                body,
                {
                    "location": {
                        "location_id": location_id,
                        "display_name": "SharedRoot",
                        "root_path_base64": _b64_nopad(str(resolved_a.parent)),
                        "revision": 2,
                        "state": "disabled",
                        "created_at_ms": 1_700_000_000_000,
                        "updated_at_ms": 1_700_000_000_100,
                    },
                    "cleanup": "listing_only",
                    "retry_authorized": False,
                    "request_equivalence_proven": False,
                },
            )
        if path == "/internal/v1/workspaces/scopes":
            if request.method == "GET":
                return httpx.Response(status.HTTP_200_OK, json=[])
            assert isinstance(body, dict)
            scope = body["scope"]
            assert isinstance(scope, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    **scope,
                    "active": True,
                    "revision": 1,
                    "generation": 1,
                    "updatedAtMs": 1_700_000_000_200,
                    "replayed": False,
                },
            )
        if path.startswith("/internal/v1/workspaces/") and path.endswith("/organizations"):
            ws_id = path.split("/")[4]
            return httpx.Response(status.HTTP_200_OK, json=_workspace_orgs_read(ws_id))
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": "not found"})

    with (
        GatewayTestClientBuilder()
        .with_local_auth_fallback_dir(path=tmp_path / "gateway-auth")
        .with_handler(handler)
        .build_client() as client
    ):
        _register_project(client, repo_a, _PROJECT_ID)
        _register_project(client, repo_b, _OTHER_WORKSPACE_ID)

        # Deleting repo-a while sibling repo-b shares the same Forge Location must NOT remove it.
        del_a = client.delete(f"{_PROJECTS}/{_PROJECT_ID}")
        assert del_a.status_code == status.HTTP_200_OK, del_a.text
        assert removed_locations == []

        # Deleting the last surviving project repo-b removes the now-orphan Forge Location.
        del_b = client.delete(f"{_PROJECTS}/{_OTHER_WORKSPACE_ID}")
        assert del_b.status_code == status.HTTP_200_OK, del_b.text
        assert len(removed_locations) == 1
        assert removed_locations[0]["location_id"] == location_id
        assert removed_locations[0]["mode"] == {"kind": "list_only"}
        # A rejected Forge reply is only logged, so the log is where a contract mismatch shows.
        assert not [m for m in caplog.messages if m.startswith("Forge location.remove failed")]
