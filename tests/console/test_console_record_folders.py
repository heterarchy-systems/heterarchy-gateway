"""Contract tests for record folders, drag-and-drop filing, and DAG/Discussion record cleanup."""

import json

import httpx
from fastapi import status

from tests.console.test_autonomous_org_scheduling import _call_mcp_tool, _issue_mcp_bearer_headers
from tests.console.test_console_org_controls_and_presets import _dag_run_wire
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_WS = "00000000-0000-7000-8000-000000000702"
_ORG = "00000000-0000-7000-8000-000000000710"
_TEAM = "00000000-0000-7000-8000-000000000711"
_OPEN_RUN = "00000000-0000-7000-8000-000000000901"
_DONE_RUN = "00000000-0000-7000-8000-000000000902"
_FOLDERS = "/diagnostics/console/item-folders"


def test_record_folders_filing_and_fail_closed_cleanup() -> None:
    """Folders file records, deleting a folder releases or hard-deletes them across Orchestration."""
    aborted: list[str] = []
    deleted_runs: set[str] = set()
    deleted_orgs: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/abort"):
            run_id = path.split("/")[-2]
            if run_id != _OPEN_RUN:
                return httpx.Response(
                    status.HTTP_409_CONFLICT,
                    json={"code": "DAG_RUN_TERMINAL", "message": "terminal", "retryable": False},
                )
            aborted.append(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json=_dag_run_wire(dag_run_id=run_id, state="ABORTED", team_id=_TEAM, title="Open"),
            )
        if request.method == "DELETE" and path.startswith(f"/v1/workspaces/{_WS}/dag-runs/"):
            run_id = path.rsplit("/", 1)[-1]
            deleted_runs.add(run_id)
            return httpx.Response(
                status.HTTP_200_OK,
                json={"workspaceId": _WS, "dagRunId": run_id, "deleted": True},
            )
        if request.method == "DELETE" and path == f"/internal/v1/organizations/{_ORG}":
            deleted_orgs.append(_ORG)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "organizationId": _ORG,
                    "deleted": True,
                    "deletedDagRunIds": [_DONE_RUN],
                    "deletedTeamIds": [_TEAM],
                },
            )
        if request.method == "GET" and path.endswith(f"/workspaces/{_WS}/dag-runs"):
            runs = [
                run
                for run in (
                    _dag_run_wire(
                        dag_run_id=_OPEN_RUN, state="ACTIVE", team_id=_TEAM, title="Open"
                    ),
                    _dag_run_wire(
                        dag_run_id=_DONE_RUN, state="SETTLED", team_id=_TEAM, title="Done"
                    ),
                )
                if run["dagRunId"] not in deleted_runs
            ]
            return httpx.Response(status.HTTP_200_OK, json={"runs": runs})
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"detail": f"Unhandled {path}"})

    with GatewayTestClientBuilder().with_handler(handle).with_test_redis().build_client() as client:
        created = client.post(
            _FOLDERS, json={"item_kind": "dag", "name": "  알파 실험  ", "workspace_id": _WS}
        )
        assert created.status_code == status.HTTP_201_CREATED, created.text
        folder_id = created.json()["folder_id"]
        assert created.json()["name"] == "알파 실험"

        disc_folder = client.post(
            _FOLDERS, json={"item_kind": "discussion", "name": "토론", "workspace_id": None}
        )
        mismatch = client.post(
            f"{_FOLDERS}/move",
            json={
                "item_kind": "dag",
                "item_ids": [_OPEN_RUN],
                "folder_id": disc_folder.json()["folder_id"],
                "workspace_id": None,
            },
        )
        assert mismatch.status_code == status.HTTP_409_CONFLICT

        moved = client.post(
            f"{_FOLDERS}/move",
            json={
                "item_kind": "dag",
                "item_ids": [f"dag-run-{_OPEN_RUN}", _DONE_RUN],
                "folder_id": folder_id,
                "workspace_id": None,
            },
        )
        assert moved.status_code == status.HTTP_200_OK, moved.text
        assert {a["item_id"] for a in moved.json()["assignments"]} == {_OPEN_RUN, _DONE_RUN}
        assert moved.json()["folders"][0]["item_count"] == 2

        renamed = client.patch(f"{_FOLDERS}/{folder_id}", json={"name": "알파 v2"})
        assert renamed.json()["name"] == "알파 v2"

        headers = _issue_mcp_bearer_headers(client=client)
        is_err, listed = _call_mcp_tool(
            client=client,
            headers=headers,
            name="heterarchy_list_dag_runs",
            arguments={"workspace_id": _WS},
        )
        assert not is_err, listed
        assert {r["dag_run_id"]: r["folder_id"] for r in json.loads(listed)["runs"]} == {
            _OPEN_RUN: folder_id,
            _DONE_RUN: folder_id,
        }

        # Deleting the folder with its records stops the open run and hard-deletes both runs.
        deleted = client.post(f"{_FOLDERS}/{folder_id}/delete", json={"delete_items": True})
        assert deleted.status_code == status.HTTP_200_OK, deleted.text
        assert set(deleted.json()["deleted_item_ids"]) == {_OPEN_RUN, _DONE_RUN}
        assert aborted == [_OPEN_RUN]
        assert deleted_runs == {_OPEN_RUN, _DONE_RUN}
        after = client.get(_FOLDERS, params={"item_kind": "dag", "workspace_id": _WS}).json()
        assert after["folders"] == [] and after["assignments"] == []
        assert "deleted_item_ids" not in after
        is_err, relisted = _call_mcp_tool(
            client=client,
            headers=headers,
            name="heterarchy_list_dag_runs",
            arguments={"workspace_id": _WS},
        )
        assert not is_err and json.loads(relisted)["runs"] == []

        # Organization folder CRUD, MCP move/list, and folder delete with delete_items=True.
        org_folder = client.post(
            _FOLDERS, json={"item_kind": "organization", "name": "퀀트 조직군", "workspace_id": _WS}
        )
        assert org_folder.status_code == status.HTTP_201_CREATED, org_folder.text
        org_folder_id = org_folder.json()["folder_id"]
        is_err_move, moved_org_mcp = _call_mcp_tool(
            client=client,
            headers=headers,
            name="heterarchy_move_items_to_folder",
            arguments={
                "item_kind": "organization",
                "item_ids": [_ORG],
                "folder_id": org_folder_id,
            },
        )
        assert not is_err_move, moved_org_mcp
        assert {a["item_id"] for a in json.loads(moved_org_mcp)["assignments"]} == {_ORG}
        org_folder_del = client.post(
            f"{_FOLDERS}/{org_folder_id}/delete", json={"delete_items": True}
        )
        assert org_folder_del.status_code == status.HTTP_200_OK, org_folder_del.text
        assert org_folder_del.json()["deleted_item_ids"] == [_ORG]
        assert deleted_orgs == [_ORG]

        # Deleting a folder without its records only releases them back to default grouping.
        keep_id = client.post(
            _FOLDERS, json={"item_kind": "discussion", "name": "보관", "workspace_id": None}
        ).json()["folder_id"]
        client.post(
            f"{_FOLDERS}/move",
            json={
                "item_kind": "discussion",
                "item_ids": ["disc-1"],
                "folder_id": keep_id,
                "workspace_id": None,
            },
        )
        released = client.post(f"{_FOLDERS}/{keep_id}/delete", json={"delete_items": False}).json()
        assert released == {
            "folder_id": keep_id,
            "released_item_ids": ["disc-1"],
            "deleted_item_ids": [],
        }

        removed = client.post(
            "/diagnostics/console/discussion-records/delete",
            json={"session_ids": ["disc-1"], "workspace_id": None},
        )
        assert removed.json()["deleted_session_ids"] == ["disc-1"]
        discussions = client.get(_FOLDERS, params={"item_kind": "discussion"}).json()
        assert "deleted_item_ids" not in discussions
