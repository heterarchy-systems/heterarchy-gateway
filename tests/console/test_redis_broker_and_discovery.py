"""Contract tests for Redis Broker probe caching and mtime-fingerprinted MCP & skill caches."""

import asyncio
import base64
import json
import os
import socket
from pathlib import Path

import httpx
import pytest

from app.console.application import console_broker_app
from app.console.application.hub import console_mcp_discovery_app
from app.console.application.inner_dto.console_broker_dto import StoredBrokerSettings
from app.console.schema.broker.console_broker_schema import BrokerSettingsResponse
from app.console.schema.hub.console_hub_schema import McpConnectionsResponse
from app.mixed_module.application import mixed_workspace_skills_app
from app.mixed_module.utils.skill_catalog_scanner import (
    SkillScanOutcomeDto,
    compute_skills_catalog_fingerprint,
    scan_skills_catalog,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleBrokerBudgetEnum,
    ConsoleCacheKeyPrefixEnum,
    ConsoleHubBudgetEnum,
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


def _open_listener() -> tuple[socket.socket, str]:
    """Open one loopback TCP listener standing in for a healthy Broker port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    addr = f"127.0.0.1:{sock.getsockname()[1]}"
    return sock, addr


@pytest.mark.asyncio
async def test_broker_read_cache_coalesces_polls_and_invalidates_on_probe_update_recover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Broker GET coalesces concurrent probes for 10s; probe/update/recover evict immediately."""
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "operator.token").write_text("broker-op-token\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))

    sock_broker, addr_broker = _open_listener()
    sock_ops, addr_ops = _open_listener()
    sock_broker_2, addr_broker_2 = _open_listener()
    sock_ops_2, addr_ops_2 = _open_listener()

    orch_gets = 0
    current_orch_addr = addr_broker
    current_orch_ops = addr_ops

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal orch_gets, current_orch_addr, current_orch_ops
        if request.url.path == "/internal/v1/broker-config" and request.method == "PUT":
            parsed = json.loads(request.content.decode("utf-8"))
            current_orch_addr = str(parsed["brokerAddress"])
            current_orch_ops = str(parsed["operationsAddress"])
            return httpx.Response(
                200,
                json={
                    "mode": "single_node",
                    "brokerAddress": current_orch_addr,
                    "operationsAddress": current_orch_ops,
                    "nodes": [],
                    "probe": {"healthy": True, "nodes": []},
                },
                request=request,
            )
        if request.url.path == "/internal/v1/broker-config" and request.method == "GET":
            orch_gets += 1
            return httpx.Response(
                200,
                json={
                    "mode": "single_node",
                    "brokerAddress": current_orch_addr,
                    "operationsAddress": current_orch_ops,
                    "nodes": [],
                    "probe": {"healthy": True, "nodes": []},
                },
                request=request,
            )
        if (
            request.url.path == "/internal/v1/broker-config/recover-owner"
            and request.method == "POST"
        ):
            return httpx.Response(
                200,
                json={"ownerEpoch": 9, "ownerInstanceId": "orch-1"},
                request=request,
            )
        return httpx.Response(404, json={}, request=request)

    probe_calls = 0
    probe_delay = 0.04
    original_probe = console_broker_app.probe_broker_settings

    async def spied_probe(
        settings: StoredBrokerSettings,
        sync_status: str,
        orchestration_calling: OrchestrationCalling,
        broker_probe_loopback_host: str | None = None,
    ) -> BrokerSettingsResponse:
        nonlocal probe_calls
        probe_calls += 1
        if probe_delay > 0.0:
            await asyncio.sleep(probe_delay)
        return await original_probe(
            settings=settings,
            sync_status=sync_status,
            orchestration_calling=orchestration_calling,
            broker_probe_loopback_host=broker_probe_loopback_host,
        )

    monkeypatch.setattr(console_broker_app, "probe_broker_settings", spied_probe)

    try:
        async with _running_redis() as (redis_url, redis_server):
            app = (
                GatewayTestClientBuilder()
                .with_redis_url(redis_url)
                .with_redis_key_prefix("brk:")
                .with_local_auth_fallback_dir(path=auth_dir)
                .with_handler(handler)
                .build_app()
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client,
            ):
                # Seed healthy single_node configuration first.
                setup = await client.post(
                    "/diagnostics/console/broker",
                    json={
                        "mode": "single_node",
                        "broker_address": addr_broker,
                        "operations_address": addr_ops,
                    },
                )
                assert setup.status_code == 200
                assert setup.json()["healthy"] is True
                probe_calls = 0
                orch_gets = 0

                # 1. Four concurrent GET polls coalesce into exactly 1 live probe and cache EX 10.
                concurrent = await asyncio.gather(
                    *(client.get("/diagnostics/console/broker") for _ in range(4))
                )
                assert [res.status_code for res in concurrent] == [200] * 4
                assert probe_calls == 1
                assert orch_gets == 1
                cached_keys = [
                    k
                    for k in redis_server.kv
                    if k.startswith(f"brk:{ConsoleCacheKeyPrefixEnum.BROKER_READ}")
                ]
                assert len(cached_keys) == 1
                cached_key = cached_keys[0]
                assert redis_server.ttls_sec[cached_key] == int(
                    ConsoleBrokerBudgetEnum.PROBE_CACHE_TTL_SECONDS
                )

                # 2. Subsequent sequential GET hits Redis with 0 new probes or upstream readbacks.
                probe_delay = 0.0
                hit = await client.get("/diagnostics/console/broker")
                assert hit.status_code == 200
                assert hit.json()["probed_at_ms"] == concurrent[0].json()["probed_at_ms"]
                assert probe_calls == 1
                assert orch_gets == 1

                # 3. Manual POST /broker/probe runs live immediately and explicitly evicts cache.
                sock_broker.close()
                probed = await client.post("/diagnostics/console/broker/probe")
                assert probed.status_code == 200
                assert probed.json()["healthy"] is False
                assert probe_calls == 2
                assert cached_key not in redis_server.kv

                # Next GET misses and sees live unhealthy state, then caches it again.
                after_probe = await client.get("/diagnostics/console/broker")
                assert after_probe.status_code == 200
                assert after_probe.json()["healthy"] is False
                assert probe_calls == 3
                assert cached_key in redis_server.kv

                # 4. Corrupt cached JSON fails open, evicts corrupt key, and recomputes cleanly.
                redis_server.kv[cached_key] = "{corrupt-json"
                recovered_from_corrupt = await client.get("/diagnostics/console/broker")
                assert recovered_from_corrupt.status_code == 200
                assert probe_calls == 4

                # 5. POST /broker update evicts prior cached key and returns new healthy live state.
                re_warmed = await client.get("/diagnostics/console/broker")
                assert re_warmed.status_code == 200
                assert cached_key in redis_server.kv
                updated = await client.post(
                    "/diagnostics/console/broker",
                    json={
                        "mode": "single_node",
                        "broker_address": addr_broker_2,
                        "operations_address": addr_ops_2,
                    },
                )
                assert updated.status_code == 200
                assert updated.json()["healthy"] is True
                assert cached_key not in redis_server.kv

                # 6. Warm cache for new topology, then POST /broker/recover-owner evicts it.
                warm_new = await client.get("/diagnostics/console/broker")
                assert warm_new.status_code == 200
                new_cached_keys = [
                    k
                    for k in redis_server.kv
                    if k.startswith(f"brk:{ConsoleCacheKeyPrefixEnum.BROKER_READ}")
                ]
                assert len(new_cached_keys) == 1
                recovered = await client.post("/diagnostics/console/broker/recover-owner")
                assert recovered.status_code == 200
                assert recovered.json()["fencing_epoch"] == 9
                assert new_cached_keys[0] not in redis_server.kv
    finally:
        for sock in (sock_broker, sock_ops, sock_broker_2, sock_ops_2):
            sock.close()


@pytest.mark.asyncio
async def test_mcp_discovery_cache_skips_reparse_and_busts_instantly_on_file_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP discovery caches for 45s by stat/mtime digest and busts immediately on config edits."""
    fake_home = tmp_path / "home"
    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        '[mcp_servers.alpha]\nurl = "https://alpha.example.test/mcp"\ndescription = "Alpha v1"\n',
        encoding="utf-8",
    )
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "beta"
    plugin_dir.mkdir(parents=True)
    plugin_manifest = plugin_dir / "plugin.json"
    plugin_manifest.write_text(
        json.dumps({"name": "beta", "displayName": "Beta v1", "description": "Beta desc v1"}),
        encoding="utf-8",
    )
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"beta": {"command": "/usr/local/bin/beta"}}}),
        encoding="utf-8",
    )
    schema_dir = fake_home / ".gemini" / "antigravity" / "mcp" / "gamma_gamma"
    schema_dir.mkdir(parents=True)
    schema_file = schema_dir / "query.json"
    schema_file.write_text(
        json.dumps({"name": "gamma_query", "description": "Gamma tool v1"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(fake_home))

    build_calls = 0
    original_build = console_mcp_discovery_app.build_mcp_connections_response

    def spied_build() -> McpConnectionsResponse:
        nonlocal build_calls
        build_calls += 1
        return original_build()

    monkeypatch.setattr(console_mcp_discovery_app, "build_mcp_connections_response", spied_build)

    async with _running_redis() as (redis_url, redis_server):
        app = (
            GatewayTestClientBuilder()
            .with_redis_url(redis_url)
            .with_redis_key_prefix("t_mcp:")
            .build_app()
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1. Cold read parses disk once and stores EX 45 under mcp:discovery:<sha256>.
            first = await client.get("/diagnostics/console/mcp-connections")
            assert first.status_code == 200
            assert build_calls == 1
            assert first.json()["codex_servers"][0]["description"] == "Alpha v1"
            mcp_keys = [
                k
                for k in redis_server.kv
                if k.startswith(f"t_mcp:{ConsoleCacheKeyPrefixEnum.MCP_DISCOVERY}")
            ]
            assert len(mcp_keys) == 1
            assert redis_server.ttls_sec[mcp_keys[0]] == int(
                ConsoleHubBudgetEnum.MCP_DISCOVERY_CACHE_TTL_SECONDS
            )

            # 2. Repeated read hits Redis cache without re-parsing disk.
            second = await client.get("/diagnostics/console/mcp-connections")
            assert second.status_code == 200
            assert second.json() == first.json()
            assert build_calls == 1

            # 3. Editing ~/.codex/config.toml busts cache immediately via mtime/size fingerprint.
            codex_cfg.write_text(
                '[mcp_servers.alpha]\nurl = "https://alpha.example.test/mcp"\n'
                'description = "Alpha v2 updated"\n',
                encoding="utf-8",
            )
            _bump_mtime(codex_cfg)
            third = await client.get("/diagnostics/console/mcp-connections")
            assert third.status_code == 200
            assert build_calls == 2
            assert third.json()["codex_servers"][0]["description"] == "Alpha v2 updated"

            # 4. Editing plugin.json or schema tool json busts cache immediately too.
            plugin_manifest.write_text(
                json.dumps(
                    {"name": "beta", "displayName": "Beta v2", "description": "Beta desc v2"}
                ),
                encoding="utf-8",
            )
            _bump_mtime(plugin_manifest)
            fourth = await client.get("/diagnostics/console/mcp-connections")
            assert fourth.status_code == 200
            assert build_calls == 3
            agy_by_id = {item["id"]: item for item in fourth.json()["antigravity_servers"]}
            assert agy_by_id["beta"]["description"] == "Beta desc v2"

            schema_file.write_text(
                json.dumps({"name": "gamma_query", "description": "Gamma tool v2"}),
                encoding="utf-8",
            )
            _bump_mtime(schema_file)
            fifth = await client.get("/diagnostics/console/mcp-connections")
            assert fifth.status_code == 200
            assert build_calls == 4
            agy_v5 = {item["id"]: item for item in fifth.json()["antigravity_servers"]}
            assert "Gamma tool v2" in agy_v5["gamma"]["description"]

            # 5. POST /mcp-connections writes config and evicts the previous cache key.
            prev_keys = set(redis_server.kv)
            upserted = await client.post(
                "/diagnostics/console/mcp-connections",
                json={
                    "id": "delta",
                    "name": "Delta",
                    "description": "Delta MCP",
                    "transport": "url",
                    "endpoint": "https://delta.example.test/mcp",
                    "auth_kind": "None",
                    "target": "antigravity",
                },
            )
            assert upserted.status_code == 200
            assert "delta" in {item["id"] for item in upserted.json()["antigravity_servers"]}
            assert any(k in redis_server.deleted_keys for k in prev_keys)


@pytest.mark.asyncio
async def test_workspace_skills_cache_hits_busts_on_skill_edit_and_preserves_bff_failure_sim(
    tmp_path: Path,
) -> None:
    """Workspace skill catalog caches by mtime digest, busts on SKILL.md edit, and honors X-BFF-Failure."""
    ws_root = tmp_path / "workspace"
    global_root = tmp_path / "global_skills"
    plugin_root = tmp_path / "plugin_skills"
    outside_dir = tmp_path / "outside"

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
    _write_skill(skill_dir=outside_dir, name="escaped", description="Do not follow")
    (global_root / "symlink-escape").symlink_to(outside_dir)

    # Fingerprinter stays symlink-safe and deterministic when nothing changes.
    fp_a = compute_skills_catalog_fingerprint(
        workspace_scope=_WORKSPACE_ID,
        workspace_root=ws_root,
        global_skill_roots=(str(global_root),),
        plugin_skill_roots=(str(plugin_root),),
    )
    fp_b = compute_skills_catalog_fingerprint(
        workspace_scope=_WORKSPACE_ID,
        workspace_root=ws_root,
        global_skill_roots=(str(global_root),),
        plugin_skill_roots=(str(plugin_root),),
    )
    assert fp_a is not None and fp_a == fp_b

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
                                "locator": "v1:loc:ws",
                                "display_name": "Repo",
                                "workspace": {
                                    "workspace_id": _WORKSPACE_ID,
                                    "workspace_revision": 1,
                                    "location_id": _LOCATION_ID,
                                    "root_path_base64": _encode_forge_root(ws_root),
                                    "root_fingerprint": "f" * 64,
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
                .with_failure_simulation(enabled=True)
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
                assert "SECRET=1" not in r1.text
                assert str(tmp_path) not in r1.text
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

                # 4. X-BFF-Failure simulation is NEVER bypassed by cache and NEVER caches failures.
                keys_before_sim = set(redis_server.kv)
                sim = await client.get(
                    "/mixed/workspace-skills",
                    params={"workspaceId": _WORKSPACE_ID},
                    headers={**ws_headers, "X-BFF-Failure": "forge_500"},
                )
                assert sim.status_code == 502
                assert sim.json()["failures"][0]["kind"] == "forge_gateway"
                assert set(redis_server.kv) == keys_before_sim

                # Subsequent normal call still succeeds cleanly from cache.
                ws_4 = await client.get(
                    "/mixed/workspace-skills",
                    params={"workspaceId": _WORKSPACE_ID},
                    headers=ws_headers,
                )
                assert ws_4.status_code == 200
                assert scan_calls == 5
    finally:
        mixed_workspace_skills_app.scan_skills_catalog = original_scan
