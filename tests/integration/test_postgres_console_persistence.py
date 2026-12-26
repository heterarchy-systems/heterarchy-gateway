"""Live PostgreSQL 17 integration tests for Alembic migrations, JSONB, pooling, and Console ORM."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from alembic import command
from app.console.database.console_chat_orm import ChatMessageORM, ChatTurnReceiptORM
from app.console.database.console_db_engine import ConsoleDatabase, _ensure_console_schema_sync
from app.console.database.console_hub_orm import (
    BrokerSettingsORM,
    ConsoleItemMetaORM,
    ConsoleProjectORM,
    ConsoleScopeIntentORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
    SkillPackageORM,
)
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.database.console_memory_orm import DagMemoryAdmissionORM
from app.console.database.console_oauth_mcp_orm import OAuthClientORM
from app.console.database.console_orm_base import ConsoleOrmBase
from app.shared.settings_modules.database_settings import DatabaseSettings
from tests.shared.gateway_test_builder import GatewaySettingsBuilder
from tests.shared.postgres_test_schema import default_test_database_url

_EXPECTED_JSONB_COLUMNS: dict[str, tuple[str, ...]] = {
    "chat_messages": ("attached_skills",),
    "skill_packages": ("skill_ids",),
    "team_presets": ("members_json",),
    "organization_presets": ("orchestrator_json", "teams_json"),
    "schedules": ("skill_ids_json", "package_skill_ids_json", "tier0_state_json"),
    "scheduled_occurrences": ("skill_ids_json",),
    "oauth_clients": ("redirect_uris", "grant_types", "response_types"),
    "console_mcp_servers": (
        "args_json",
        "env_keys_json",
        "pinned_tools_json",
        "workspace_ids_json",
    ),
    "organization_ceo_messages": ("mcp_receipt_json",),
}

_DROPPED_TABLES_0004: tuple[str, ...] = (
    "oauth_codes",
    "org_teams",
    "leader_elections",
    "governance_proposals",
    "schedule_configs",
)

_GATEWAY_ROOT = Path(__file__).resolve().parents[2]


def _resolve_live_postgres_settings() -> DatabaseSettings | None:
    """Build PostgreSQL DatabaseSettings targeting the dedicated test database only."""
    try:
        settings = (
            GatewaySettingsBuilder()
            .with_database_url(value=default_test_database_url())
            .build_database()
        )
    except ValidationError:
        return None
    return settings


async def _require_live_postgres() -> DatabaseSettings:
    """Return validated live PostgreSQL settings or skip cleanly when offline."""
    settings = _resolve_live_postgres_settings()
    if settings is None:
        pytest.skip("PostgreSQL DatabaseSettings is not configured in this environment")
    probe_db = ConsoleDatabase.from_settings(settings=settings)
    try:
        await probe_db.check_connection()
    except Exception as error:
        pytest.skip(f"Live PostgreSQL server is unreachable: {error}")
    finally:
        await probe_db.dispose()
    return settings


def _run_alembic_with_connection(
    *,
    connection: Connection,
    action: str,
    target: str,
) -> None:
    """Execute Alembic upgrade/downgrade directly on a schema-pinned PostgreSQL connection."""
    alembic_cfg = Config(str(_GATEWAY_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(_GATEWAY_ROOT / "alembic"))
    alembic_cfg.attributes["connection"] = connection
    if action == "upgrade":
        command.upgrade(alembic_cfg, target)
    else:
        command.downgrade(alembic_cfg, target)


def _inspect_schema_parity(
    connection: Connection,
    *,
    schema_name: str,
) -> tuple[set[str], dict[str, dict[str, str]], dict[str, set[str]], str | None]:
    """Inspect tables, column SQL types, index names, and Alembic revision in one schema."""
    inspector = inspect(connection)
    tables = set(inspector.get_table_names(schema=schema_name))
    column_types: dict[str, dict[str, str]] = {}
    index_names: dict[str, set[str]] = {}
    for table_name in tables:
        if table_name == "alembic_version":
            continue
        column_types[table_name] = {
            column["name"]: str(column["type"]).upper()
            for column in inspector.get_columns(table_name, schema=schema_name)
        }
        index_names[table_name] = {
            index["name"]
            for index in inspector.get_indexes(table_name, schema=schema_name)
            if index["name"] is not None
        }
    context = MigrationContext.configure(connection)
    current_rev = context.get_current_revision()
    return tables, column_types, index_names, current_rev


@pytest.mark.asyncio
async def test_postgres_alembic_schema_parity_jsonb_pooling_and_crud() -> None:
    """Verify Alembic head/downgrade, JSONB types, pool config, and ORM CRUD on live PostgreSQL 17."""
    settings = await _require_live_postgres()

    # 1. Verify ConsoleDatabase async pool bounds and pre-ping against live Postgres settings.
    pooled_db = ConsoleDatabase.from_settings(settings=settings)
    try:
        await pooled_db.check_connection()
        engine = pooled_db._engine
        pool = engine.pool
        assert isinstance(pool, AsyncAdaptedQueuePool)
        assert pool.size() == settings.database_pool_size
        assert pool._max_overflow == settings.database_max_overflow
        assert pool._timeout == settings.database_pool_timeout_seconds
        assert pool._pre_ping is True
        assert pool._recycle == 1800
        parsed = make_url(settings.database_url)
        assert pooled_db.display_target() == parsed.render_as_string(hide_password=True)
    finally:
        await pooled_db.dispose()

    # 2. Verify fresh Alembic upgrade -> parity -> _ensure_console_schema_sync -> CRUD -> downgrade
    # inside a disposable PostgreSQL schema without touching public data.
    schema_name = f"gw_pg_test_{uuid4().hex[:12]}"
    admin_engine = create_async_engine(settings.database_url)
    isolated_engine = create_async_engine(
        settings.database_url,
        pool_size=2,
        max_overflow=1,
        pool_timeout=5.0,
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema_name}},
    )
    try:
        async with admin_engine.begin() as admin_conn:
            await admin_conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

        def _run_upgrade(sync_conn: Connection) -> None:
            sync_conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version "
                    "(version_num VARCHAR(255) NOT NULL PRIMARY KEY)"
                )
            )
            _run_alembic_with_connection(
                connection=sync_conn,
                action="upgrade",
                target="head",
            )

        async with isolated_engine.begin() as conn:
            await conn.run_sync(_run_upgrade)
            tables, col_types, idx_names, current_rev = await conn.run_sync(
                lambda sync_conn: _inspect_schema_parity(
                    connection=sync_conn, schema_name=schema_name
                )
            )

        expected_tables = set(ConsoleOrmBase.metadata.tables.keys())
        assert tables - {"alembic_version"} == expected_tables
        assert set(_DROPPED_TABLES_0004).isdisjoint(tables)
        assert current_rev == "0013_drop_item_metadata_soft_delete"
        assert "is_deleted" not in col_types["console_item_metadata"]
        assert "tls_enabled" not in col_types["broker_settings"]
        assert "probed_at_ms" not in col_types["broker_settings"]

        for table_name, table in ConsoleOrmBase.metadata.tables.items():
            expected_cols = {col.name for col in table.columns}
            assert expected_cols == set(col_types[table_name].keys()), table_name
            expected_indexes = {idx.name for idx in table.indexes if idx.name is not None}
            assert expected_indexes.issubset(idx_names[table_name]), table_name

        for table_name, jsonb_cols in _EXPECTED_JSONB_COLUMNS.items():
            for col_name in jsonb_cols:
                assert col_types[table_name][col_name] == "JSONB", (table_name, col_name)

        # Verify _ensure_console_schema_sync is completely idempotent on top of Alembic head.
        async with isolated_engine.begin() as conn:
            await conn.run_sync(_ensure_console_schema_sync)

        async with isolated_engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="downgrade",
                    target="0010_schedule_liveness_and_deadman",
                )
            )
            tables, col_types, _indexes, current_rev = await conn.run_sync(
                lambda sync_conn: _inspect_schema_parity(
                    connection=sync_conn,
                    schema_name=schema_name,
                )
            )
            assert current_rev == "0010_schedule_liveness_and_deadman"
            assert "pinned_tools_json" not in col_types["console_mcp_servers"]
            await conn.execute(
                text(
                    "INSERT INTO console_mcp_servers "
                    "(server_id, display_name, transport, command, args_json, url, "
                    "env_keys_json, access_class, scope, workspace_ids_json, enabled, "
                    "description, updated_at_ms) VALUES "
                    "('legacy-pin-row', 'Legacy pin row', 'stdio', 'uvx', '[]'::jsonb, "
                    "NULL, '[]'::jsonb, 'read_only', 'global', '[]'::jsonb, TRUE, "
                    "'pre-pin install', 1)"
                )
            )
            await conn.run_sync(_ensure_console_schema_sync)
            legacy_pins = await conn.scalar(
                text(
                    "SELECT pinned_tools_json FROM console_mcp_servers "
                    "WHERE server_id = 'legacy-pin-row'"
                )
            )
            assert legacy_pins == []
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="upgrade",
                    target="head",
                )
            )
            current_rev = await conn.run_sync(
                lambda sync_conn: MigrationContext.configure(sync_conn).get_current_revision()
            )
            assert current_rev == "0013_drop_item_metadata_soft_delete"
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="downgrade",
                    target="0012_ceo_message_mcp_receipt",
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO console_item_metadata "
                    "(item_kind, item_id, workspace_id, custom_title, is_favorite, is_deleted, "
                    "parent_item_id, execution_mode, updated_at_ms) VALUES "
                    "('dag', 'soft-deleted-dag', 'ws-1', NULL, FALSE, TRUE, NULL, NULL, 1), "
                    "('dag', 'live-dag', 'ws-1', 'Live', TRUE, FALSE, NULL, NULL, 2)"
                )
            )
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="upgrade",
                    target="head",
                )
            )
            surviving = (
                (
                    await conn.execute(
                        text("SELECT item_id FROM console_item_metadata ORDER BY item_id")
                    )
                )
                .scalars()
                .all()
            )
            assert surviving == ["live-dag"]
            await conn.execute(text("DELETE FROM console_item_metadata"))

        # Verify real PostgreSQL 17 ORM CRUD, JSONB persistence, and unique/check constraints.
        session_factory = async_sessionmaker(
            bind=isolated_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        async with session_factory() as session:
            session.add(
                ChatMessageORM(
                    message_id="pg-msg-1",
                    thread_id="pg-thread-1",
                    workspace_id="ws-1",
                    role="user",
                    content="hello postgres 17",
                    model_id="gpt-6.2-astra",
                    effect="high",
                    fast_mode=False,
                    attached_skills=["codegraph-operator", "codebase-refactor-guardian"],
                    created_at_ms=1_700_000_000_001,
                )
            )
            session.add(
                ChatTurnReceiptORM(
                    turn_id="pg-turn-1",
                    thread_id="pg-thread-1",
                    workspace_id="ws-1",
                    execution_status="completed",
                    error_code=None,
                    created_at_ms=1_700_000_000_002,
                )
            )
            session.add(
                ConsoleProjectORM(
                    project_id="pg-proj-1",
                    display_name="PG Test Project",
                    host_path=str(_GATEWAY_ROOT / "pg-test-project"),
                    adopted_workspace_id="ws-adopted-1",
                    created_at_ms=1_700_000_000_001,
                    updated_at_ms=1_700_000_000_001,
                )
            )
            session.add(
                ConsoleScopeIntentORM(
                    project_id="pg-proj-1",
                    attempt_id="pg-attempt-1",
                    status="CONFIRMED",
                    updated_at_ms=1_700_000_000_002,
                    payload_json='{"schema_version":1,"project_id":"pg-proj-1"}',
                )
            )
            session.add(
                ConsoleItemMetaORM(
                    item_kind="chat",
                    item_id="pg-thread-1",
                    workspace_id="ws-1",
                    custom_title="PG Thread",
                    is_favorite=True,
                    parent_item_id="pg-proj-1",
                    execution_mode="chat",
                    updated_at_ms=1_700_000_000_003,
                )
            )
            session.add(
                SkillPackageORM(
                    package_id="pg-pack-1",
                    display_name="PG Pack",
                    description="PostgreSQL JSONB round-trip check",
                    skill_ids=["skill-a", "skill-b"],
                    updated_at_ms=1_700_000_000_004,
                )
            )
            session.add(
                ScheduleORM(
                    schedule_id="pg-sched-1",
                    title="Nightly",
                    workspace_id="ws-1",
                    workspace_name="ws-1",
                    prompt_text="check health",
                    cron_expression="0 0 * * *",
                    frequency_label="daily",
                    skill_package_id="pg-pack-1",
                    enabled=True,
                    last_run_at_ms=None,
                    last_run_status=None,
                    created_at_ms=1_700_000_000_005,
                    updated_at_ms=1_700_000_000_005,
                    team_id="11111111-2222-4333-8444-555555555555",
                    team_name="Ops Team",
                    organization_id="22222222-3333-4444-8555-666666666666",
                    created_by_kind="user",
                    source_session_id=None,
                    approval_state="approved",
                    escalation_reason=None,
                    inject_prior_summary=True,
                    trigger_json='{"kind":"cron"}',
                    action_json='{"kind":"chat"}',
                    skill_ids_json=["skill-a"],
                    package_skill_ids_json=["skill-b"],
                    next_run_at_ms=1_700_000_060_000,
                    admission_revision=1,
                )
            )
            session.add(
                ScheduledOccurrenceORM(
                    occurrence_id="pg-occ-1",
                    schedule_id="pg-sched-1",
                    trigger_key="2026-12-04T00:00Z",
                    action_json='{"kind":"chat"}',
                    workspace_id="ws-1",
                    workspace_name="ws-1",
                    prompt_text="check health",
                    skill_ids_json=["skill-a", "skill-b"],
                    execution_kind="chat",
                    status="pending",
                    due_at_ms=1_700_000_060_000,
                    created_at_ms=1_700_000_000_006,
                    updated_at_ms=1_700_000_000_006,
                    revision=1,
                    executor_id=None,
                    claim_token=None,
                    dispatch_started_at_ms=None,
                    execution_id=None,
                    error=None,
                    result_summary="All green",
                )
            )
            public_client_auth_method = "none"
            session.add(
                OAuthClientORM(
                    client_id="pg-client-1",
                    client_name="PG OAuth Client",
                    redirect_uris=["http://127.0.0.1:8080/cb"],
                    grant_types=["authorization_code"],
                    response_types=["code"],
                    token_endpoint_auth_method=public_client_auth_method,
                    client_secret_sha256=None,
                    client_id_issued_at=1_700_000_000,
                )
            )
            session.add(
                ConsoleMcpServerORM(
                    server_id="alexandria",
                    display_name="Alexandria",
                    transport="stdio",
                    command="uvx",
                    args_json=["alexandria-mcp"],
                    url=None,
                    env_keys_json=["ALEXANDRIA_TOKEN"],
                    pinned_tools_json=[
                        {
                            "tool_name": "read_note",
                            "input_schema_hash": "a" * 64,
                            "access": "READ",
                        }
                    ],
                    access_class="read_only",
                    enabled=True,
                    description="Knowledge vault MCP",
                    updated_at_ms=1_700_000_000_007,
                )
            )
            session.add(
                DagMemoryAdmissionORM(
                    dag_run_id="33333333-3333-4333-8333-333333333333",
                    candidate_slug="pg-memory-1",
                    workspace_id="11111111-1111-4111-8111-111111111111",
                    disposition="ADMITTED_AUTO",
                    idempotency_key="dag-memory:33333333-3333-4333-8333-333333333333:pg-memory-1",
                    content_fingerprint_sha256="e" * 64,
                    deferred_decision_id=None,
                    deferred_status=None,
                    rationale="Verified Postgres CRUD parity",
                    provenance_json="{}",
                    candidate_json="{}",
                    alexandria_receipt_json=None,
                    created_at_ms=1_700_000_000_008,
                    updated_at_ms=1_700_000_000_008,
                )
            )
            await session.commit()

        async with session_factory() as verify_session:
            msg = await verify_session.scalar(
                select(ChatMessageORM).where(ChatMessageORM.message_id == "pg-msg-1")
            )
            assert msg is not None
            assert msg.attached_skills == ["codegraph-operator", "codebase-refactor-guardian"]
            project = await verify_session.get(ConsoleProjectORM, "pg-proj-1")
            assert project is not None
            assert project.adopted_workspace_id == "ws-adopted-1"
            intent = await verify_session.get(ConsoleScopeIntentORM, ("pg-proj-1", "pg-attempt-1"))
            assert intent is not None
            assert intent.status == "CONFIRMED"
            sched = await verify_session.get(ScheduleORM, "pg-sched-1")
            assert sched is not None
            assert sched.organization_id == "22222222-3333-4444-8555-666666666666"
            meta = await verify_session.get(ConsoleItemMetaORM, ("chat", "pg-thread-1"))
            assert meta is not None
            assert meta.parent_item_id == "pg-proj-1"
            assert meta.execution_mode == "chat"
            mcp_srv = await verify_session.get(ConsoleMcpServerORM, "alexandria")
            assert mcp_srv is not None
            assert mcp_srv.args_json == ["alexandria-mcp"]
            assert mcp_srv.pinned_tools_json == [
                {"tool_name": "read_note", "input_schema_hash": "a" * 64, "access": "READ"}
            ]
            assert mcp_srv.scope == "global"
            assert mcp_srv.workspace_ids_json == []
            mem_row = await verify_session.get(
                DagMemoryAdmissionORM,
                ("33333333-3333-4333-8333-333333333333", "pg-memory-1"),
            )
            assert mem_row is not None
            assert mem_row.disposition == "ADMITTED_AUTO"

        # Verify singleton CHECK constraint on broker_settings enforces fail-closed behavior.
        async with session_factory() as bad_session:
            bad_session.add(
                BrokerSettingsORM(
                    settings_id=2,
                    mode="single_node",
                    broker_address="127.0.0.1:8811",
                    operations_address="127.0.0.1:9811",
                    cluster_nodes_json="[]",
                    quorum_size=1,
                    fencing_epoch=1,
                    updated_at_ms=1,
                )
            )
            with pytest.raises(IntegrityError):
                await bad_session.commit()
            await bad_session.rollback()

        # Verify clean downgrade to base drops every ORM table, then re-upgrade to head succeeds.
        async with isolated_engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="downgrade",
                    target="base",
                )
            )
            remaining_tables, _, _, downgraded_rev = await conn.run_sync(
                lambda sync_conn: _inspect_schema_parity(
                    connection=sync_conn, schema_name=schema_name
                )
            )
            assert remaining_tables == {"alembic_version"}
            assert downgraded_rev is None
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="upgrade",
                    target="head",
                )
            )
            restored_tables, _, _, restored_rev = await conn.run_sync(
                lambda sync_conn: _inspect_schema_parity(
                    connection=sync_conn, schema_name=schema_name
                )
            )
            assert restored_tables - {"alembic_version"} == expected_tables
            assert restored_rev == "0013_drop_item_metadata_soft_delete"
    finally:
        await isolated_engine.dispose()
        async with admin_engine.begin() as admin_conn:
            await admin_conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        await admin_engine.dispose()


def _seed_pre_0004_legacy_rows(connection: Connection) -> None:
    """Populate a revision-0003 schema with legacy KV/table rows that 0004 must migrate or drop."""
    connection.execute(
        text(
            "INSERT INTO oauth_codes "
            "(code_sha256, client_id, redirect_uri, scope, code_challenge, "
            "code_challenge_method, expires_at_ms, used, created_at_ms) "
            "VALUES ('c1', 'cli-1', 'http://127.0.0.1/cb', 'mcp', 'ch', 'S256', 999, false, 1)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO org_teams (team_id, workspace_id, doc_json, created_at_ms) "
            "VALUES ('team-1', 'ws-1', '{}', 1)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO leader_elections "
            "(election_id, workspace_id, team_id, doc_json, opened_at_ms) "
            "VALUES ('el-1', 'ws-1', 'team-1', '{}', 1)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO governance_proposals "
            "(proposal_id, workspace_id, doc_json, created_at_ms) "
            "VALUES ('prop-1', 'ws-1', '{}', 1)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO console_projects "
            "(project_id, display_name, host_path, created_at_ms, updated_at_ms) "
            "VALUES ('proj-1', 'Alpha', '/tmp/alpha', 10, 20)"
        )
    )
    alias_payload = json.dumps(
        {
            "schema_version": 1,
            "project_id": "proj-1",
            "workspace_id": "ws-adopted-99",
            "updated_at_ms": 30,
        }
    )
    intent_payload = json.dumps(
        {
            "schema_version": 1,
            "project_id": "proj-1",
            "attempt_id": "att-1",
            "status": "CONFIRMED",
            "updated_at_ms": 40,
        }
    )
    connection.execute(
        text("INSERT INTO hub_meta (key, value) VALUES (:k, :v)"),
        [
            {"k": "governance_seeded_v1:ws-1", "v": "1"},
            {"k": "scope_alias:proj-1", "v": alias_payload},
            {"k": "scope_intent:proj-1:att-1", "v": intent_payload},
            {"k": "scope_intent:proj-1:corrupt-1", "v": "{bad json"},
            {"k": "cli_path:codex", "v": "/usr/local/bin/codex"},
        ],
    )
    connection.execute(
        text(
            "INSERT INTO schedules "
            "(schedule_id, title, workspace_id, workspace_name, prompt_text, cron_expression, "
            "frequency_label, skill_package_id, enabled, last_run_at_ms, last_run_status, "
            "created_at_ms) VALUES "
            "('sched-active', 'Active', 'ws-1', 'WS', 'run', '0 * * * *', 'hourly', NULL, "
            "true, NULL, NULL, 100), "
            "('sched-legacy', 'Legacy', NULL, 'Gen', 'old', '* * * * *', 'min', NULL, "
            "true, 50, 'TRIGGERED', 90)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO schedule_configs "
            "(schedule_id, trigger_json, action_json, skill_ids_json, package_skill_ids_json, "
            "next_run_at_ms, admission_revision, created_at_ms) VALUES "
            '(\'sched-active\', \'{"kind":"cron"}\', \'{"kind":"chat"}\', '
            "'[\"skill-x\"]'::jsonb, '[\"skill-y\"]'::jsonb, 200, 3, 100)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO broker_settings "
            "(settings_id, mode, broker_address, operations_address, cluster_nodes_json, "
            "tls_enabled, quorum_size, fencing_epoch, probed_at_ms, updated_at_ms) VALUES "
            "(1, 'single_node', '127.0.0.1:8811', '127.0.0.1:9811', '[]', true, 1, 5, 777, 888)"
        )
    )


@pytest.mark.asyncio
async def test_postgres_0003_to_0004_alembic_and_ensure_schema_converge_identically() -> None:
    """Both Alembic 0004 and ConsoleDatabase.ensure_schema() must converge 0003 data identically."""
    settings = await _require_live_postgres()
    admin_engine = create_async_engine(settings.database_url)
    expected_tables = set(ConsoleOrmBase.metadata.tables.keys())

    try:
        for mode in ("alembic", "ensure_schema"):
            schema_name = f"gw_pg_mig_{mode}_{uuid4().hex[:8]}"
            isolated_engine = create_async_engine(
                settings.database_url,
                pool_size=2,
                max_overflow=1,
                connect_args={"server_settings": {"search_path": schema_name}},
            )
            try:
                async with admin_engine.begin() as admin_conn:
                    await admin_conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

                def _upgrade_to_0003_and_seed(sync_conn: Connection) -> None:
                    sync_conn.execute(
                        text(
                            "CREATE TABLE IF NOT EXISTS alembic_version "
                            "(version_num VARCHAR(255) NOT NULL PRIMARY KEY)"
                        )
                    )
                    _run_alembic_with_connection(
                        connection=sync_conn,
                        action="upgrade",
                        target="0003_console_projects_meta",
                    )
                    _seed_pre_0004_legacy_rows(connection=sync_conn)

                async with isolated_engine.begin() as conn:
                    await conn.run_sync(_upgrade_to_0003_and_seed)
                    if mode == "alembic":
                        await conn.run_sync(
                            lambda sync_conn: _run_alembic_with_connection(
                                connection=sync_conn,
                                action="upgrade",
                                target="head",
                            )
                        )
                    else:
                        await conn.run_sync(_ensure_console_schema_sync)

                    tables, col_types, idx_names, _rev = await conn.run_sync(
                        lambda sync_conn, target_schema=schema_name: _inspect_schema_parity(
                            connection=sync_conn, schema_name=target_schema
                        )
                    )
                    assert tables - {"alembic_version"} == expected_tables, mode
                    assert set(_DROPPED_TABLES_0004).isdisjoint(tables), mode
                    assert "tls_enabled" not in col_types["broker_settings"], mode
                    assert "probed_at_ms" not in col_types["broker_settings"], mode
                    assert (
                        "ix_console_projects_adopted_workspace_id" in idx_names["console_projects"]
                    )
                    assert "ix_schedules_next_run_at_ms" in idx_names["schedules"]
                    assert "ix_schedules_team_id" in idx_names["schedules"]
                    assert "result_summary" in col_types["scheduled_occurrences"]

                    hub_keys = list(
                        await conn.scalars(text("SELECT key FROM hub_meta ORDER BY key"))
                    )
                    if mode == "alembic":
                        assert hub_keys == ["cli_path:codex"], mode

                        adopted_ws = await conn.scalar(
                            text(
                                "SELECT adopted_workspace_id FROM console_projects "
                                "WHERE project_id = 'proj-1'"
                            )
                        )
                        assert adopted_ws == "ws-adopted-99", mode

                        intents = (
                            await conn.execute(
                                text(
                                    "SELECT attempt_id, status, updated_at_ms, payload_json "
                                    "FROM console_scope_intents WHERE project_id = 'proj-1' "
                                    "ORDER BY attempt_id ASC"
                                )
                            )
                        ).all()
                        assert len(intents) == 2, mode
                        assert intents[0][0] == "att-1" and intents[0][1] == "CONFIRMED"
                        assert intents[0][2] == 40
                        assert intents[1][0] == "corrupt-1" and intents[1][3] == "{bad json"
                    else:
                        assert {
                            "cli_path:codex",
                            "scope_alias:proj-1",
                            "scope_intent:proj-1:att-1",
                            "scope_intent:proj-1:corrupt-1",
                            "governance_seeded_v1:ws-1",
                        }.issubset(set(hub_keys)), mode

                    active_sched = (
                        await conn.execute(
                            text(
                                "SELECT trigger_json, action_json, skill_ids_json, "
                                "package_skill_ids_json, next_run_at_ms, admission_revision "
                                "FROM schedules WHERE schedule_id = 'sched-active'"
                            )
                        )
                    ).one()
                    assert tuple(active_sched) == (
                        '{"kind":"cron"}',
                        '{"kind":"chat"}',
                        ["skill-x"],
                        ["skill-y"],
                        200,
                        3,
                    ), mode

                    legacy_sched = (
                        await conn.execute(
                            text(
                                "SELECT trigger_json, action_json, skill_ids_json, "
                                "admission_revision FROM schedules WHERE schedule_id = 'sched-legacy'"
                            )
                        )
                    ).one()
                    assert tuple(legacy_sched) == (None, None, [], 0), mode

                    team_targets = (
                        await conn.execute(
                            text(
                                "SELECT schedule_id, team_id, organization_id FROM schedules "
                                "ORDER BY schedule_id"
                            )
                        )
                    ).all()
                    assert [tuple(row) for row in team_targets] == [
                        ("sched-active", None, None),
                        ("sched-legacy", None, None),
                    ], mode

                    broker_row = (
                        await conn.execute(
                            text(
                                "SELECT mode, broker_address, fencing_epoch "
                                "FROM broker_settings WHERE settings_id = 1"
                            )
                        )
                    ).one()
                    assert tuple(broker_row) == ("single_node", "127.0.0.1:8811", 5), mode
            finally:
                await isolated_engine.dispose()
                async with admin_engine.begin() as admin_conn:
                    await admin_conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
    finally:
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_0005_to_0006_keeps_legacy_team_schedules_and_rolls_back() -> None:
    """0006 adds a NULL organization_id to existing team schedules and its downgrade keeps rows."""
    settings = await _require_live_postgres()
    schema_name = f"gw_pg_0006_{uuid4().hex[:8]}"
    admin_engine = create_async_engine(settings.database_url)
    isolated_engine = create_async_engine(
        settings.database_url,
        pool_size=2,
        max_overflow=1,
        connect_args={"server_settings": {"search_path": schema_name}},
    )
    select_row = text(
        "SELECT schedule_id, team_id, team_name, approval_state, admission_revision "
        "FROM schedules WHERE schedule_id = 'sched-team'"
    )
    expected_row = ("sched-team", "11111111-2222-4333-8444-555555555555", "Ops", "approved", 4)
    try:
        async with admin_engine.begin() as admin_conn:
            await admin_conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

        def _upgrade_to_0005_and_seed(sync_conn: Connection) -> None:
            sync_conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version "
                    "(version_num VARCHAR(255) NOT NULL PRIMARY KEY)"
                )
            )
            _run_alembic_with_connection(
                connection=sync_conn, action="upgrade", target="0005_org_autonomous_schedules"
            )
            sync_conn.execute(
                text(
                    "INSERT INTO schedules (schedule_id, title, workspace_id, workspace_name, "
                    "prompt_text, cron_expression, frequency_label, skill_package_id, enabled, "
                    "last_run_at_ms, last_run_status, created_at_ms, updated_at_ms, team_id, "
                    "team_name, created_by_kind, source_session_id, approval_state, "
                    "escalation_reason, inject_prior_summary, trigger_json, action_json, "
                    "skill_ids_json, package_skill_ids_json, next_run_at_ms, admission_revision) "
                    "VALUES ('sched-team', 'Team', 'ws-1', 'WS', 'run', '0 * * * *', 'hourly', "
                    "NULL, true, NULL, NULL, 1, 1, '11111111-2222-4333-8444-555555555555', 'Ops', "
                    "'user', NULL, 'approved', NULL, true, '{}', '{}', '[]'::jsonb, '[]'::jsonb, "
                    "NULL, 4)"
                )
            )

        async with isolated_engine.begin() as conn:
            await conn.run_sync(_upgrade_to_0005_and_seed)
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn, action="upgrade", target="head"
                )
            )
            assert tuple((await conn.execute(select_row)).one()) == expected_row
            organization_id = await conn.scalar(
                text("SELECT organization_id FROM schedules WHERE schedule_id = 'sched-team'")
            )
            assert organization_id is None
            await conn.run_sync(
                lambda sync_conn: _run_alembic_with_connection(
                    connection=sync_conn,
                    action="downgrade",
                    target="0005_org_autonomous_schedules",
                )
            )
            _, col_types, _, rev = await conn.run_sync(
                lambda sync_conn: _inspect_schema_parity(
                    connection=sync_conn, schema_name=schema_name
                )
            )
            assert rev == "0005_org_autonomous_schedules"
            assert "organization_id" not in col_types["schedules"]
            assert tuple((await conn.execute(select_row)).one()) == expected_row
    finally:
        await isolated_engine.dispose()
        async with admin_engine.begin() as admin_conn:
            await admin_conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        await admin_engine.dispose()
