"""ASGI and security boundary tests for the Mixed workspace/global skills catalog."""

import asyncio
import base64
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.mixed_module.utils.skill_catalog_scanner import (
    MAX_SKILL_COUNT,
    compute_skills_catalog_fingerprint,
    parse_skill_frontmatter,
    scan_skills_catalog,
)
from app.shared.ingredient_element.gateway.mixed_enums import SkillScopeEnum
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import decode_forge_root_path, expand_configured_skill_roots
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RequestHandler

_WORKSPACE_ID = "10000000-0000-7000-8000-000000000001"
_OTHER_WORKSPACE_ID = "10000000-0000-7000-8000-000000000002"
_LOCATION_ENABLED_ID = "20000000-0000-7000-8000-000000000011"
_LOCATION_DISABLED_ID = "20000000-0000-7000-8000-000000000012"
_SKILLS_PATH = "/mixed/workspace-skills"


def _encode_forge_root(path: Path) -> str:
    encoded = base64.urlsafe_b64encode(str(path).encode("utf-8")).decode("ascii")
    return encoded.rstrip("=")


def _write_skill(
    *,
    skill_dir: Path,
    name: str,
    description: str,
    body: str = "SECRET_PROMPT_BODY\nTOKEN=sk-never-leak\n",
) -> None:
    skill_dir.mkdir(parents=True, exist_ok=True)
    content = f"---\nname: {name}\ndescription: {description}\n---\n\n{body}"
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")


def _build_forge_handler(
    *,
    workspace_root: Path | None,
    observed_requests: list[httpx.Request] | None,
    include_registered_workspace: bool = True,
    unavailable_workspace: bool = False,
    location_error: tuple[int, str, str] | None,
) -> RequestHandler:
    def handler(request: httpx.Request) -> httpx.Response:
        if observed_requests is not None:
            observed_requests.append(request)
        decoded = decode_json(request.content)
        if not isinstance(decoded, dict):
            return httpx.Response(400, json={"detail": "expected object"}, request=request)
        request_id = decoded.get("request_id")
        path = request.url.path

        if path == "/api/v1/commands/location.list":
            if location_error is not None:
                err_status, err_code, err_message = location_error
                return httpx.Response(
                    err_status,
                    json={
                        "forge_api": 1,
                        "request_id": request_id,
                        "ok": False,
                        "error": {
                            "code": err_code,
                            "message": err_message,
                            "category": "authentication",
                            "retryable": False,
                            "recovery_action": "authenticate",
                            "recovery_hint": "",
                            "readback": None,
                        },
                    },
                    request=request,
                )
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": _LOCATION_ENABLED_ID,
                                "display_name": "Enabled Location",
                                "revision": 5,
                                "state": "enabled",
                            },
                            {
                                "location_id": _LOCATION_DISABLED_ID,
                                "display_name": "Disabled Location",
                                "revision": 2,
                                "state": "disabled",
                            },
                        ]
                    },
                },
                request=request,
            )

        if path == "/api/v1/commands/workspace.inventory":
            entries: list[JsonValue] = []
            if workspace_root is not None and include_registered_workspace:
                if unavailable_workspace:
                    entries.append(
                        {
                            "status": "unavailable",
                            "locator": f"hf1:{_LOCATION_ENABLED_ID}:5:d3M",
                            "reason": "CONTROL_WORKSPACE_STATE_UNAVAILABLE",
                            "known_workspace_id": _WORKSPACE_ID,
                        }
                    )
                else:
                    entries.append(
                        {
                            "status": "registered",
                            "locator": f"hf1:{_LOCATION_ENABLED_ID}:5:d3M",
                            "display_name": "Target Repo",
                            "workspace": {
                                "workspace_id": _WORKSPACE_ID,
                                "workspace_revision": 3,
                                "location_id": _LOCATION_ENABLED_ID,
                                "root_path_base64": _encode_forge_root(workspace_root),
                                "root_fingerprint": "f" * 32,
                                "created_at_ms": 100,
                                "updated_at_ms": 200,
                            },
                        }
                    )
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {
                        "location_id": _LOCATION_ENABLED_ID,
                        "location_revision": 5,
                        "entries": entries,
                    },
                },
                request=request,
            )

        return httpx.Response(404, json={"detail": "not found"}, request=request)

    return handler


def test_workspace_skills_global_and_plugin_mode_omits_auth_and_bodies(
    tmp_path: Path,
) -> None:
    global_root = tmp_path / "global_skills"
    plugin_root = tmp_path / "plugin_skills"

    _write_skill(
        skill_dir=global_root / "alpha-skill",
        name='"alpha-skill"',
        description=">-\n  Reads metadata\n  only without body leaks.",
        body="SENSITIVE_SYSTEM_PROMPT=do-not-expose\n",
    )
    _write_skill(
        skill_dir=plugin_root / "nested" / "plug-skill",
        name="'plug-skill'",
        description="'Plugin assistant helper'",
        body="ANOTHER_PRIVATE_INSTRUCTIONS\n",
    )
    # Skipped directories (.git, node_modules) and missing-frontmatter files must not appear.
    _write_skill(
        skill_dir=global_root / ".git" / "ignored-skill",
        name="ignored-git",
        description="must be ignored",
    )
    (global_root / "broken-skill").mkdir(parents=True)
    (global_root / "broken-skill" / "SKILL.md").write_text("# No frontmatter\n", encoding="utf-8")

    observed: list[httpx.Request] = []
    client: TestClient = (
        GatewayTestClientBuilder()
        .with_global_skill_roots((str(global_root),))
        .with_plugin_skill_roots((str(plugin_root),))
        .with_handler(
            _build_forge_handler(
                workspace_root=None, observed_requests=observed, location_error=None
            )
        )
        .build_client()
    )

    with client:
        response = client.get(_SKILLS_PATH)

    assert response.status_code == 200
    assert observed == []
    assert "SENSITIVE_SYSTEM_PROMPT" not in response.text
    assert "ANOTHER_PRIVATE_INSTRUCTIONS" not in response.text
    assert str(tmp_path) not in response.text
    assert response.json() == {
        "workspaceId": None,
        "skills": [
            {
                "name": "alpha-skill",
                "description": "Reads metadata only without body leaks.",
                "scope": "global",
                "relativeId": "alpha-skill",
            },
            {
                "name": "plug-skill",
                "description": "Plugin assistant helper",
                "scope": "plugin",
                "relativeId": "nested/plug-skill",
            },
        ],
        "truncated": False,
    }


def test_workspace_skills_resolves_root_via_forge_and_rejects_raw_paths_or_missing_auth(
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "real_workspace"
    global_root = tmp_path / "global_skills"
    _write_skill(
        skill_dir=workspace_root / ".agents" / "skills" / "agent-skill",
        name="agent-skill",
        description="Workspace agents skill",
    )
    _write_skill(
        skill_dir=workspace_root / ".codex" / "skills" / "codex-skill",
        name="codex-skill",
        description="Workspace codex skill",
    )
    _write_skill(
        skill_dir=global_root / "user-skill",
        name="user-skill",
        description="Global user skill",
    )

    observed: list[httpx.Request] = []
    client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots((str(global_root),))
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=workspace_root, observed_requests=observed, location_error=None
            )
        )
        .build_client()
    )

    with client:
        # Missing or whitespace Forge auth must fail 401 without calling Forge.
        for headers in ({}, {"X-Forge-Authorization": "   "}):
            unauth = client.get(
                _SKILLS_PATH, params={"workspaceId": _WORKSPACE_ID}, headers=headers
            )
            assert unauth.status_code == 401
        assert observed == []

        # Raw filesystem path params and invalid query keys must fail 422.
        invalid_queries = (
            {"path": str(workspace_root)},
            {"workspaceId": "not-a-uuid"},
            {"workspaceId": _WORKSPACE_ID, "root": "/etc"},
        )
        for params in invalid_queries:
            bad = client.get(
                _SKILLS_PATH,
                params=params,
                headers={"X-Forge-Authorization": "Bearer forge-token"},
            )
            assert bad.status_code == 422

        duplicate = client.get(
            f"{_SKILLS_PATH}?workspaceId={_WORKSPACE_ID}&workspaceId={_WORKSPACE_ID}",
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
        assert duplicate.status_code == 422

        # Valid Forge-backed workspace scan calls location.list -> workspace.inventory once each.
        ok = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )

    assert ok.status_code == 200
    assert [req.url.path for req in observed] == [
        "/api/v1/commands/location.list",
        "/api/v1/commands/workspace.inventory",
    ]
    for req in observed:
        assert req.headers["authorization"] == "Bearer forge-token"
    assert str(tmp_path) not in ok.text
    assert "SECRET_PROMPT_BODY" not in ok.text
    assert ok.json() == {
        "workspaceId": _WORKSPACE_ID,
        "skills": [
            {
                "name": "user-skill",
                "description": "Global user skill",
                "scope": "global",
                "relativeId": "user-skill",
            },
            {
                "name": "agent-skill",
                "description": "Workspace agents skill",
                "scope": "workspace",
                "relativeId": ".agents/skills/agent-skill",
            },
            {
                "name": "codex-skill",
                "description": "Workspace codex skill",
                "scope": "workspace",
                "relativeId": ".codex/skills/codex-skill",
            },
        ],
        "truncated": False,
    }


def test_workspace_skills_handles_missing_workspace_404_and_forge_error_propagation(
    tmp_path: Path,
) -> None:
    missing_client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots(())
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=tmp_path,
                include_registered_workspace=False,
                observed_requests=None,
                location_error=None,
            )
        )
        .build_client()
    )
    unavailable_client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots(())
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=tmp_path,
                unavailable_workspace=True,
                observed_requests=None,
                location_error=None,
            )
        )
        .build_client()
    )
    forge_denied_client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots(())
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=tmp_path,
                location_error=(400, "AUTH_FAILED", "authentication failed"),
                observed_requests=None,
            )
        )
        .build_client()
    )

    with missing_client:
        missing_res = missing_client.get(
            _SKILLS_PATH,
            params={"workspaceId": _OTHER_WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
    assert missing_res.status_code == 404

    with unavailable_client:
        unavailable_res = unavailable_client.get(
            _SKILLS_PATH,
            params={"workspaceId": _WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
    assert unavailable_res.status_code == 404

    with forge_denied_client:
        denied_res = forge_denied_client.get(
            _SKILLS_PATH,
            params={"workspaceId": _WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer bad-token"},
        )
    assert denied_res.status_code == 400
    assert denied_res.json()["failures"][0]["kind"] == "forge_source"


def test_workspace_skills_attributes_forge_transport_failure_and_gateway_deadline() -> None:
    """A lost Forge is a Forge 502; an exceeded deadline is a Gateway 504 that cancels the read."""
    cancelled: list[bool] = []

    class _StalledBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            yield b"{}"

    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("forge down", request=request)

    def stalled(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_StalledBody())

    cases: dict[str, tuple[RequestHandler, int, str, str]] = {
        "transport": (lost, 502, "forge", "forge_gateway"),
        "deadline": (stalled, 504, "gateway", "mixed_gateway_timeout"),
    }
    for name, (handler, expected_status, backend, kind) in cases.items():
        with (
            GatewayTestClientBuilder()
            .with_global_skill_roots(())
            .with_plugin_skill_roots(())
            .with_handler(handler)
            .build_client() as client
        ):
            response = client.get(
                _SKILLS_PATH,
                params={"workspaceId": _WORKSPACE_ID},
                headers={"X-Forge-Authorization": "Bearer forge-token"},
            )
        assert response.status_code == expected_status, (name, response.text)
        failures = response.json()["failures"]
        assert [(item["backend"], item["kind"]) for item in failures] == [(backend, kind)], name
    assert cancelled == [True]


def test_workspace_skills_rejects_symlinks_caps_file_bytes_and_caps_count(tmp_path: Path) -> None:
    outside_dir = tmp_path / "outside_secret"
    _write_skill(
        skill_dir=outside_dir,
        name="escaped-secret",
        description="Should never be read via symlink",
    )

    ws_root = tmp_path / "workspace"
    agents_skills = ws_root / ".agents" / "skills"
    _write_skill(
        skill_dir=agents_skills / "safe-bounded",
        name="safe-bounded",
        description="Safe skill within workspace",
        body="A" * 70_000,
    )
    # Symlink skill dir escaping root
    (agents_skills / "symlink-dir").symlink_to(outside_dir)
    # Symlink SKILL.md inside non-symlink skill dir
    sym_file_dir = agents_skills / "symlink-file-skill"
    sym_file_dir.mkdir(parents=True)
    (sym_file_dir / "SKILL.md").symlink_to(outside_dir / "SKILL.md")
    # Symlink .codex directory escaping workspace
    (ws_root / ".codex").symlink_to(outside_dir)

    outcome = scan_skills_catalog(
        workspace_root=ws_root,
        global_skill_roots=(),
        plugin_skill_roots=(),
    )
    assert [(item.name, item.scope, item.relative_id) for item in outcome.skills] == [
        ("safe-bounded", SkillScopeEnum.WORKSPACE, ".agents/skills/safe-bounded")
    ]
    assert outcome.truncated is False

    # Symlink workspace root itself returned by Forge must resolve to 404.
    symlink_ws = tmp_path / "symlink_ws"
    symlink_ws.symlink_to(ws_root)
    symlink_ws_client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots(())
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=symlink_ws, observed_requests=None, location_error=None
            )
        )
        .build_client()
    )
    with symlink_ws_client:
        sym_response = symlink_ws_client.get(
            _SKILLS_PATH,
            params={"workspaceId": _WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
    assert sym_response.status_code == 404

    # Capped skill count (> 256) sets truncated=True and limits returned entries to 256.
    many_root = tmp_path / "many_skills"
    for index in range(MAX_SKILL_COUNT + 5):
        _write_skill(
            skill_dir=many_root / f"skill-{index:03d}",
            name=f"skill-{index:03d}",
            description=f"Skill number {index}",
        )
    capped = scan_skills_catalog(
        workspace_root=None,
        global_skill_roots=(str(many_root),),
        plugin_skill_roots=(),
    )
    assert len(capped.skills) == MAX_SKILL_COUNT
    assert capped.truncated is True


def test_skill_frontmatter_and_forge_root_decoding_edge_cases() -> None:
    assert parse_skill_frontmatter(text="---\nname: ok\n---\nbody") == ("ok", "")
    assert parse_skill_frontmatter(text="---\ndescription: no name\n---\n") is None
    assert parse_skill_frontmatter(text="---\nname: bad\x00byte\n---\n") is None
    assert parse_skill_frontmatter(text="no closing fence\nname: x\n") is None

    for invalid_b64 in ("", "abc=", "not-valid-b64!!!", _encode_forge_root(Path("relative/path"))):
        with pytest.raises(ValueError):
            decode_forge_root_path(encoded=invalid_b64)


def test_diagnostics_contract_validates_mixed_workspace_skills_response() -> None:
    client = GatewayTestClientBuilder().build_client()
    payload: JsonValue = {
        "workspaceId": _WORKSPACE_ID,
        "skills": [
            {
                "name": "codegraph-operator",
                "description": "Use CodeGraph CLI or MCP.",
                "scope": "global",
                "relativeId": "codegraph-operator",
            }
        ],
        "truncated": False,
    }
    with client:
        response = client.post(
            "/diagnostics/contracts/mixed.workspace_skills/validate",
            json={"value": payload},
        )
    assert response.status_code == 200
    assert response.json()["valid"] is True


def test_workspace_skills_falls_back_to_console_project_when_absent_from_forge_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve skills from Console-registered project folder when Forge inventory lacks workspace."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    local_repo = tmp_path / "herterarchy-local"
    _write_skill(
        skill_dir=local_repo / ".agents" / "skills" / "local-repo-skill",
        name="local-repo-skill",
        description="Skill inside Console-registered local project",
    )
    global_root = tmp_path / "global_skills"
    _write_skill(
        skill_dir=global_root / "shared-global-skill",
        name="shared-global-skill",
        description="Global skill",
    )

    client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots((str(global_root),))
        .with_plugin_skill_roots(())
        .with_handler(
            _build_forge_handler(
                workspace_root=tmp_path / "other_forge_ws",
                include_registered_workspace=False,
                observed_requests=None,
                location_error=None,
            )
        )
        .build_client()
    )

    with client:
        created = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _OTHER_WORKSPACE_ID,
                "display_name": "herterarchy",
                "host_path": str(local_repo),
            },
        )
        assert created.status_code == 200

        # Works both with X-Forge-Authorization (when Forge lacks workspace) and without it
        with_auth = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _OTHER_WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
        assert with_auth.status_code == 200
        assert [s["name"] for s in with_auth.json()["skills"]] == [
            "shared-global-skill",
            "local-repo-skill",
        ]

        without_auth = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _OTHER_WORKSPACE_ID},
        )
        assert without_auth.status_code == 200
        assert [s["name"] for s in without_auth.json()["skills"]] == [
            "shared-global-skill",
            "local-repo-skill",
        ]


def test_workspace_skills_isolates_unrelated_unavailable_forge_locations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Healthy workspaces resolve despite unrelated FORGE_UNAVAILABLE locations."""
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)

    healthy_ws = tmp_path / "healthy-forge-ws"
    _write_skill(
        skill_dir=healthy_ws / ".agents" / "skills" / "healthy-ws-skill",
        name="healthy-ws-skill",
        description="Skill from healthy Forge location",
    )
    console_ws = tmp_path / "console-fallback-ws"
    _write_skill(
        skill_dir=console_ws / ".agents" / "skills" / "console-ws-skill",
        name="console-ws-skill",
        description="Skill from Console fallback project",
    )
    dead_location_id = "20000000-0000-7000-8000-000000000099"

    def multi_location_handler(request: httpx.Request) -> httpx.Response:
        decoded = decode_json(request.content)
        assert isinstance(decoded, dict)
        request_id = decoded.get("request_id")
        if request.url.path == "/api/v1/commands/location.list":
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": dead_location_id,
                                "display_name": "Stale Disposable Location",
                                "revision": 1,
                                "state": "enabled",
                            },
                            {
                                "location_id": _LOCATION_ENABLED_ID,
                                "display_name": "Healthy Location",
                                "revision": 5,
                                "state": "enabled",
                            },
                        ]
                    },
                },
                request=request,
            )
        if request.url.path == "/api/v1/commands/workspace.inventory":
            payload = decoded.get("payload")
            assert isinstance(payload, dict)
            if payload.get("location_id") == dead_location_id:
                return httpx.Response(
                    409,
                    json={
                        "forge_api": 1,
                        "request_id": request_id,
                        "ok": False,
                        "error": {
                            "code": "FORGE_UNAVAILABLE",
                            "message": "the Location is unavailable",
                            "category": "workspace_state",
                            "retryable": False,
                            "recovery_action": "inspect_workspace",
                            "recovery_hint": "",
                            "readback": None,
                        },
                    },
                    request=request,
                )
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": request_id,
                    "ok": True,
                    "result": {
                        "location_id": _LOCATION_ENABLED_ID,
                        "location_revision": 5,
                        "entries": [
                            {
                                "status": "registered",
                                "locator": f"hf1:{_LOCATION_ENABLED_ID}:5:d3M",
                                "display_name": "Healthy Repo",
                                "workspace": {
                                    "workspace_id": _WORKSPACE_ID,
                                    "workspace_revision": 1,
                                    "location_id": _LOCATION_ENABLED_ID,
                                    "root_path_base64": _encode_forge_root(healthy_ws),
                                    "root_fingerprint": "a" * 32,
                                    "created_at_ms": 100,
                                    "updated_at_ms": 200,
                                },
                            }
                        ],
                    },
                },
                request=request,
            )
        return httpx.Response(404, json={"detail": "not found"}, request=request)

    client = (
        GatewayTestClientBuilder()
        .with_global_skill_roots(())
        .with_plugin_skill_roots(())
        .with_handler(multi_location_handler)
        .build_client()
    )

    with client:
        ok = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
        assert ok.status_code == 200
        assert [s["name"] for s in ok.json()["skills"]] == ["healthy-ws-skill"]

        unresolved = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _OTHER_WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
        assert unresolved.status_code == 409
        assert unresolved.json()["failures"][0]["response"]["error"]["code"] == "FORGE_UNAVAILABLE"

        created = client.post(
            "/diagnostics/console/projects",
            json={
                "project_id": _OTHER_WORKSPACE_ID,
                "display_name": "console-fallback",
                "host_path": str(console_ws),
            },
        )
        assert created.status_code == 200

        recovered = client.get(
            _SKILLS_PATH,
            params={"workspaceId": _OTHER_WORKSPACE_ID},
            headers={"X-Forge-Authorization": "Bearer forge-token"},
        )
        assert recovered.status_code == 200
        assert [s["name"] for s in recovered.json()["skills"]] == ["console-ws-skill"]


def test_expand_and_scan_multi_global_and_plugin_wildcard_roots_reject_symlinks(
    tmp_path: Path,
) -> None:
    agents_skills = tmp_path / ".agents" / "skills"
    codex_skills = tmp_path / ".codex" / "skills"
    plugins_dir = tmp_path / ".gemini" / "config" / "plugins"
    outside_dir = tmp_path / "outside"
    _write_skill(
        skill_dir=agents_skills / "persona-architect",
        name="persona-architect",
        description="Primary global persona skill",
    )
    _write_skill(
        skill_dir=codex_skills / "persona-architect",
        name="persona-architect",
        description="Shadowed codex duplicate",
    )
    _write_skill(
        skill_dir=plugins_dir / "heterarchy-alexandria" / "skills" / "alexandria-library",
        name="alexandria-library",
        description="Plugin Alexandria brief workflow",
    )
    _write_skill(
        skill_dir=outside_dir / "evil-plugin" / "skills" / "escaped-plugin-skill",
        name="escaped-plugin-skill",
        description="Must not cross symlink boundary",
    )
    (plugins_dir / "symlinked-plugin").symlink_to(
        outside_dir / "evil-plugin",
        target_is_directory=True,
    )
    _write_skill(
        skill_dir=outside_dir / "escaped-skill",
        name="escaped-skill",
        description="Must not cross global symlink",
    )
    (codex_skills / "symlinked-skill").symlink_to(
        outside_dir / "escaped-skill",
        target_is_directory=True,
    )

    global_cfg = (str(agents_skills), str(codex_skills))
    plugin_cfg = (f"{plugins_dir}/*/skills",)
    expanded_plugins = expand_configured_skill_roots(raw_roots=plugin_cfg)
    assert expanded_plugins == ((plugins_dir / "heterarchy-alexandria" / "skills").resolve(),)

    outcome = scan_skills_catalog(
        workspace_root=None,
        global_skill_roots=global_cfg,
        plugin_skill_roots=plugin_cfg,
    )
    by_key = {(item.scope, item.name): item.description for item in outcome.skills}
    assert by_key == {
        (SkillScopeEnum.GLOBAL, "persona-architect"): "Primary global persona skill",
        (SkillScopeEnum.PLUGIN, "alexandria-library"): "Plugin Alexandria brief workflow",
    }

    before_fp = compute_skills_catalog_fingerprint(
        workspace_scope="",
        workspace_root=None,
        global_skill_roots=global_cfg,
        plugin_skill_roots=plugin_cfg,
    )
    _write_skill(
        skill_dir=plugins_dir / "heterarchy-alexandria" / "skills" / "alexandria-graph-care",
        name="alexandria-graph-care",
        description="Added plugin skill updates fingerprint",
    )
    after_fp = compute_skills_catalog_fingerprint(
        workspace_scope="",
        workspace_root=None,
        global_skill_roots=global_cfg,
        plugin_skill_roots=plugin_cfg,
    )
    assert before_fp is not None
    assert after_fp is not None
    assert after_fp != before_fp
