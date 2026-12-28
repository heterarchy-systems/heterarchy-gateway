"""Contract tests for the mtime-fingerprinted workspace skill cache in Redis."""

import base64
import os
from pathlib import Path

import httpx
import pytest

from app.mixed_module.application import mixed_workspace_skills_app
from app.mixed_module.utils.skill_catalog_scanner import (
    SkillScanOutcomeDto,
    scan_skills_catalog,
)
from app.shared.ingredient_element.gateway.mixed_enums import (
    MixedCacheKeyPrefixEnum,
    MixedSkillsCacheBudgetEnum,
)
from app.shared.types.json_contract import decode_json
from tests.shared.discussion_test_builder import write_skill_md as _write_skill
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.resp_test_server import running_resp_server as _running_redis

_WORKSPACE_ID = "10000000-0000-7000-8000-000000000101"
_LOCATION_ID = "20000000-0000-7000-8000-000000000111"


def _encode_forge_root(path: Path) -> str:
    """Encode a workspace root path as unpadded URL-safe base64 matching Forge."""
    return base64.urlsafe_b64encode(str(path).encode("utf-8")).decode("ascii").rstrip("=")


def _bump_mtime(path: Path) -> None:
    """Advance a file's mtime by +1s so coarse filesystems observe an unambiguous change."""
    st = path.lstat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


@pytest.mark.asyncio
async def test_workspace_skills_cache_hits_and_busts_on_skill_edit(
    tmp_path: Path,
) -> None:
    """Workspace skill catalog caches by mtime digest and busts on SKILL.md edit."""
    ws_root = tmp_path / "workspace"
    global_root = tmp_path / "global_skills"
    plugin_root = tmp_path / "plugin_skills"

    ws_skill = _write_skill(
        skill_dir=ws_root / ".agents" / "skills" / "ws-skill",
        name="ws-skill",
        description="Workspace v1",
    )
    global_skill = _write_skill(
        skill_dir=global_root / "g-skill",
        name="g-skill",
        description="Global v1",
    )
    plugin_skill = _write_skill(
        skill_dir=plugin_root / "nested" / "p-skill",
        name="p-skill",
        description="Plugin v1",
    )

    def forge_handler(request: httpx.Request) -> httpx.Response:
        decoded = decode_json(request.content)
        assert isinstance(decoded, dict)
        req_id = decoded.get("request_id")
        if request.url.path == "/api/v1/commands/location.list":
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": req_id,
                    "ok": True,
                    "result": {
                        "entries": [
                            {
                                "location_id": _LOCATION_ID,
                                "display_name": "Main",
                                "revision": 1,
                                "state": "enabled",
                            }
                        ]
                    },
                },
                request=request,
            )
        if request.url.path == "/api/v1/commands/workspace.inventory":
            return httpx.Response(
                200,
                json={
                    "forge_api": 1,
                    "request_id": req_id,
                    "ok": True,
                    "result": {
                        "location_id": _LOCATION_ID,
                        "location_revision": 1,
                        "entries": [
                            {
                                "status": "registered",
                                "locator": f"hf1:{_LOCATION_ID}:1:d3M",
                                "display_name": "Repo",
                                "workspace": {
                                    "workspace_id": _WORKSPACE_ID,
                                    "workspace_revision": 1,
                                    "location_id": _LOCATION_ID,
                                    "root_path_base64": _encode_forge_root(ws_root),
                                    "root_fingerprint": "f" * 32,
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

    scan_calls = 0

    def spied_scan(
        *,
        workspace_root: Path | None,
        global_skill_roots: tuple[str, ...],
        plugin_skill_roots: tuple[str, ...],
    ) -> SkillScanOutcomeDto:
        nonlocal scan_calls
        scan_calls += 1
        return scan_skills_catalog(
            workspace_root=workspace_root,
            global_skill_roots=global_skill_roots,
            plugin_skill_roots=plugin_skill_roots,
        )

    original_scan = mixed_workspace_skills_app.scan_skills_catalog
    mixed_workspace_skills_app.scan_skills_catalog = spied_scan

    try:
        async with _running_redis() as (redis_url, redis_server):
            app = (
                GatewayTestClientBuilder()
                .with_global_skill_roots((str(global_root),))
                .with_plugin_skill_roots((str(plugin_root),))
                .with_redis_url(redis_url)
                .with_redis_key_prefix("sk:")
                .with_handler(forge_handler)
                .build_app()
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client,
            ):
                # 1. Global/plugin mode: cold scan populates EX 45; second call hits Redis.
                r1 = await client.get("/mixed/workspace-skills")
                assert r1.status_code == 200
                assert scan_calls == 1
                skill_keys = [
                    k
                    for k in redis_server.kv
                    if k.startswith(f"sk:{MixedCacheKeyPrefixEnum.WORKSPACE_SKILLS}")
                ]
                assert len(skill_keys) == 1
                assert redis_server.ttls_sec[skill_keys[0]] == int(
                    MixedSkillsCacheBudgetEnum.CATALOG_CACHE_TTL_SECONDS
                )

                r2 = await client.get("/mixed/workspace-skills")
                assert r2.status_code == 200
                assert r2.json() == r1.json()
                assert scan_calls == 1

                # 2. Editing global or nested plugin SKILL.md busts cache immediately.
                _write_skill(
                    skill_dir=global_skill.parent,
                    name="g-skill",
                    description="Global v2 updated",
                )
                _bump_mtime(global_skill)
                r3 = await client.get("/mixed/workspace-skills")
                assert r3.status_code == 200
                assert scan_calls == 2
                by_name = {s["name"]: s["description"] for s in r3.json()["skills"]}
                assert by_name["g-skill"] == "Global v2 updated"

                _write_skill(
                    skill_dir=plugin_skill.parent,
                    name="p-skill",
                    description="Plugin v2 updated",
                )
                _bump_mtime(plugin_skill)
                r4 = await client.get("/mixed/workspace-skills")
                assert r4.status_code == 200
                assert scan_calls == 3
                by_name_4 = {s["name"]: s["description"] for s in r4.json()["skills"]}
                assert by_name_4["p-skill"] == "Plugin v2 updated"

                # 3. Forge-scoped workspace mode caches hits and busts on workspace SKILL.md edit.
                ws_headers = {"X-Forge-Authorization": "Bearer forge-token"}
                ws_1 = await client.get(
                    "/mixed/workspace-skills",
                    params={"workspaceId": _WORKSPACE_ID},
                    headers=ws_headers,
                )
                assert ws_1.status_code == 200
                assert scan_calls == 4
                ws_2 = await client.get(
                    "/mixed/workspace-skills",
                    params={"workspaceId": _WORKSPACE_ID},
                    headers=ws_headers,
                )
                assert ws_2.status_code == 200
                assert ws_2.json() == ws_1.json()
                assert scan_calls == 4

                _write_skill(
                    skill_dir=ws_skill.parent,
                    name="ws-skill",
                    description="Workspace v2 updated",
                )
                _bump_mtime(ws_skill)
                ws_3 = await client.get(
                    "/mixed/workspace-skills",
                    params={"workspaceId": _WORKSPACE_ID},
                    headers=ws_headers,
                )
                assert ws_3.status_code == 200
                assert scan_calls == 5
                ws_by_name = {s["name"]: s["description"] for s in ws_3.json()["skills"]}
                assert ws_by_name["ws-skill"] == "Workspace v2 updated"
    finally:
        mixed_workspace_skills_app.scan_skills_catalog = original_scan
