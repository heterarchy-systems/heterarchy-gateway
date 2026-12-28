"""Async SQLAlchemy engine, session factory, and idempotent schema convergence."""

import asyncio

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Inspector, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql.elements import TextClause

from app.console.database import (  # noqa: F401 - register ORM tables on ConsoleOrmBase metadata
    console_chat_orm,
    console_hub_orm,
    console_mcp_registry_orm,
    console_oauth_mcp_orm,
)
from app.console.database.console_orm_base import ConsoleOrmBase
from app.shared.settings_modules.database_settings import DatabaseSettings

_CONSOLE_ITEM_METADATA_COLUMN_MIGRATIONS: tuple[tuple[str, TextClause], ...] = (
    (
        "parent_item_id",
        text(
            "ALTER TABLE console_item_metadata ADD COLUMN IF NOT EXISTS parent_item_id VARCHAR(200)"
        ),
    ),
    (
        "execution_mode",
        text(
            "ALTER TABLE console_item_metadata ADD COLUMN IF NOT EXISTS execution_mode VARCHAR(32)"
        ),
    ),
    (
        "folder_id",
        text("ALTER TABLE console_item_metadata ADD COLUMN IF NOT EXISTS folder_id VARCHAR(64)"),
    ),
)

_SCHEDULE_MERGED_COLUMN_MIGRATIONS: tuple[tuple[str, tuple[TextClause, ...]], ...] = (
    (
        "trigger_json",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS trigger_json TEXT"),),
    ),
    (
        "action_json",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS action_json TEXT"),),
    ),
    (
        "skill_ids_json",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS skill_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb"
            ),
            text("ALTER TABLE schedules ALTER COLUMN skill_ids_json DROP DEFAULT"),
        ),
    ),
    (
        "package_skill_ids_json",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS package_skill_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb"
            ),
            text("ALTER TABLE schedules ALTER COLUMN package_skill_ids_json DROP DEFAULT"),
        ),
    ),
    (
        "next_run_at_ms",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS next_run_at_ms BIGINT"),),
    ),
    (
        "admission_revision",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS admission_revision BIGINT NOT NULL DEFAULT 0"
            ),
            text("ALTER TABLE schedules ALTER COLUMN admission_revision DROP DEFAULT"),
        ),
    ),
    (
        "team_id",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS team_id VARCHAR(128)"),),
    ),
    (
        "team_name",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS team_name VARCHAR(255)"),),
    ),
    (
        "organization_id",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS organization_id VARCHAR(128)"),),
    ),
    (
        "organizer_profile_id",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS organizer_profile_id VARCHAR(128)"),),
    ),
    (
        "organizer_name",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS organizer_name VARCHAR(255)"),),
    ),
    (
        "organizer_role",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS organizer_role VARCHAR(128)"),),
    ),
    (
        "created_by_kind",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS created_by_kind VARCHAR(32) NOT NULL DEFAULT 'user'"
            ),
            text("ALTER TABLE schedules ALTER COLUMN created_by_kind DROP DEFAULT"),
        ),
    ),
    (
        "source_session_id",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS source_session_id VARCHAR(160)"),),
    ),
    (
        "approval_state",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS approval_state VARCHAR(32) NOT NULL DEFAULT 'approved'"
            ),
            text("ALTER TABLE schedules ALTER COLUMN approval_state DROP DEFAULT"),
        ),
    ),
    (
        "escalation_reason",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS escalation_reason TEXT"),),
    ),
    (
        "inject_prior_summary",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS inject_prior_summary BOOLEAN NOT NULL DEFAULT true"
            ),
            text("ALTER TABLE schedules ALTER COLUMN inject_prior_summary DROP DEFAULT"),
        ),
    ),
    (
        "updated_at_ms",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS updated_at_ms BIGINT NOT NULL DEFAULT 0"
            ),
            text("UPDATE schedules SET updated_at_ms = created_at_ms WHERE updated_at_ms = 0"),
            text("ALTER TABLE schedules ALTER COLUMN updated_at_ms DROP DEFAULT"),
        ),
    ),
    (
        "on_parked",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS on_parked VARCHAR(32) NOT NULL DEFAULT 'skip'"
            ),
        ),
    ),
    (
        "last_healthy_at_ms",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS last_healthy_at_ms BIGINT"),),
    ),
    (
        "deadman_alerted_at_ms",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS deadman_alerted_at_ms BIGINT"),),
    ),
    (
        "consecutive_failures",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS consecutive_failures BIGINT NOT NULL DEFAULT 0"
            ),
        ),
    ),
    (
        "consecutive_degraded_count",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS consecutive_degraded_count BIGINT NOT NULL DEFAULT 0"
            ),
        ),
    ),
    (
        "max_consecutive_failures",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS max_consecutive_failures BIGINT NOT NULL DEFAULT 3"
            ),
        ),
    ),
    (
        "circuit_open_at_ms",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS circuit_open_at_ms BIGINT"),),
    ),
    (
        "max_tick_duration_seconds",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS max_tick_duration_seconds BIGINT"),),
    ),
    (
        "forced_full_audit_every_k",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS forced_full_audit_every_k INTEGER"),),
    ),
    (
        "tier0_tick_count",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS tier0_tick_count INTEGER NOT NULL DEFAULT 0"
            ),
        ),
    ),
    (
        "tier0_scout_miss_count",
        (
            text(
                "ALTER TABLE schedules "
                "ADD COLUMN IF NOT EXISTS tier0_scout_miss_count INTEGER NOT NULL DEFAULT 0"
            ),
        ),
    ),
    (
        "tier0_state_json",
        (text("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS tier0_state_json JSONB"),),
    ),
)

# Keep historical admissions and dependent objects, even if a writer races startup.
DROP_EMPTY_DAG_MEMORY_ADMISSIONS = text("""
    DO $migration$
    BEGIN
        IF EXISTS (
            SELECT FROM pg_class
            WHERE oid = to_regclass(format('%I.dag_memory_admissions', current_schema()))
              AND relkind = 'r' AND NOT relispartition AND NOT relrowsecurity
        ) THEN
            LOCK TABLE dag_memory_admissions IN ACCESS EXCLUSIVE MODE NOWAIT;
            IF NOT EXISTS (SELECT FROM dag_memory_admissions) THEN
                DROP TABLE dag_memory_admissions RESTRICT;
            END IF;
        END IF;
    EXCEPTION
        WHEN dependent_objects_still_exist OR lock_not_available OR undefined_table THEN NULL;
    END
    $migration$
""")

_OBSOLETE_DROP_TABLE_STATEMENTS: tuple[tuple[str, TextClause], ...] = (
    ("oauth_codes", text("DROP TABLE IF EXISTS oauth_codes")),
    ("governance_proposals", text("DROP TABLE IF EXISTS governance_proposals")),
    ("leader_elections", text("DROP TABLE IF EXISTS leader_elections")),
    ("org_teams", text("DROP TABLE IF EXISTS org_teams")),
    ("broker_settings", text("DROP TABLE IF EXISTS broker_settings")),
    ("dag_memory_admissions", DROP_EMPTY_DAG_MEMORY_ADMISSIONS),
)

_CONSOLE_MCP_SERVERS_COLUMN_MIGRATIONS: tuple[tuple[str, TextClause], ...] = (
    (
        "scope",
        text(
            "ALTER TABLE console_mcp_servers "
            "ADD COLUMN IF NOT EXISTS scope VARCHAR(16) NOT NULL DEFAULT 'global'"
        ),
    ),
    (
        "workspace_ids_json",
        text(
            "ALTER TABLE console_mcp_servers "
            "ADD COLUMN IF NOT EXISTS workspace_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb"
        ),
    ),
    (
        "pinned_tools_json",
        text(
            "ALTER TABLE console_mcp_servers "
            "ADD COLUMN IF NOT EXISTS pinned_tools_json JSONB NOT NULL DEFAULT '[]'::jsonb"
        ),
    ),
)


def _migrate_console_projects_and_schedules_sync(
    *,
    connection: Connection,
    inspector: Inspector,
    existing_tables: set[str],
) -> None:
    """Converge console_projects, schedules, and schedule_configs columns.

    Args:
        connection: Active synchronous SQLAlchemy connection.
        inspector: SQLAlchemy inspector bound to connection.
        existing_tables: Table names observed prior to cleanup.
    """
    existing_meta_cols = {col["name"] for col in inspector.get_columns("console_item_metadata")}
    for column_name, pg_ddl in _CONSOLE_ITEM_METADATA_COLUMN_MIGRATIONS:
        if column_name not in existing_meta_cols:
            connection.execute(pg_ddl)
    if "is_deleted" in existing_meta_cols:
        connection.execute(text("DELETE FROM console_item_metadata WHERE is_deleted = true"))
        connection.execute(
            text("ALTER TABLE console_item_metadata DROP COLUMN IF EXISTS is_deleted")
        )
    meta_indexes = {
        index["name"]
        for index in inspector.get_indexes("console_item_metadata")
        if index["name"] is not None
    }
    if "ix_console_item_metadata_folder_id" not in meta_indexes:
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_console_item_metadata_folder_id "
                "ON console_item_metadata (folder_id)"
            )
        )

    existing_project_cols = {col["name"] for col in inspector.get_columns("console_projects")}
    if "adopted_workspace_id" not in existing_project_cols:
        connection.execute(
            text(
                "ALTER TABLE console_projects "
                "ADD COLUMN IF NOT EXISTS adopted_workspace_id VARCHAR(128)"
            )
        )
    project_indexes = {
        index["name"]
        for index in inspector.get_indexes("console_projects")
        if index["name"] is not None
    }
    if "ix_console_projects_adopted_workspace_id" not in project_indexes:
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_console_projects_adopted_workspace_id "
                "ON console_projects (adopted_workspace_id)"
            )
        )

    existing_schedule_cols = {col["name"] for col in inspector.get_columns("schedules")}
    for column_name, ddl_statements in _SCHEDULE_MERGED_COLUMN_MIGRATIONS:
        if column_name not in existing_schedule_cols:
            for stmt in ddl_statements:
                connection.execute(stmt)
    schedule_indexes = {
        index["name"] for index in inspector.get_indexes("schedules") if index["name"] is not None
    }
    if "ix_schedules_next_run_at_ms" not in schedule_indexes:
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_schedules_next_run_at_ms "
                "ON schedules (next_run_at_ms)"
            )
        )
    if "ix_schedules_team_id" not in schedule_indexes:
        connection.execute(
            text("CREATE INDEX IF NOT EXISTS ix_schedules_team_id ON schedules (team_id)")
        )

    existing_occurrence_cols = {
        col["name"] for col in inspector.get_columns("scheduled_occurrences")
    }
    if "result_summary" not in existing_occurrence_cols:
        connection.execute(
            text("ALTER TABLE scheduled_occurrences ADD COLUMN IF NOT EXISTS result_summary TEXT")
        )
    if "safe_mode_tick" not in existing_occurrence_cols:
        connection.execute(
            text(
                "ALTER TABLE scheduled_occurrences "
                "ADD COLUMN IF NOT EXISTS safe_mode_tick BOOLEAN NOT NULL DEFAULT false"
            )
        )

    if "schedule_configs" in existing_tables:
        connection.execute(
            text(
                """
                UPDATE schedules AS s
                SET trigger_json = c.trigger_json,
                    action_json = c.action_json,
                    skill_ids_json = c.skill_ids_json,
                    package_skill_ids_json = c.package_skill_ids_json,
                    next_run_at_ms = c.next_run_at_ms,
                    admission_revision = c.admission_revision
                FROM schedule_configs AS c
                WHERE s.schedule_id = c.schedule_id
                  AND s.trigger_json IS NULL
                """
            )
        )
        connection.execute(text("DROP TABLE IF EXISTS schedule_configs"))

    if "console_mcp_servers" in existing_tables:
        existing_mcp_cols = {col["name"] for col in inspector.get_columns("console_mcp_servers")}
        for column_name, ddl_stmt in _CONSOLE_MCP_SERVERS_COLUMN_MIGRATIONS:
            if column_name not in existing_mcp_cols:
                connection.execute(ddl_stmt)

    if "organization_ceo_messages" in existing_tables:
        existing_ceo_cols = {
            col["name"] for col in inspector.get_columns("organization_ceo_messages")
        }
        if "mcp_receipt_json" not in existing_ceo_cols:
            connection.execute(
                text(
                    "ALTER TABLE organization_ceo_messages "
                    "ADD COLUMN IF NOT EXISTS mcp_receipt_json JSONB"
                )
            )


def _ensure_console_schema_sync(connection: Connection) -> None:
    """Create missing Console ORM tables and converge legacy schemas idempotently.

    Args:
        connection: Synchronous SQLAlchemy connection bridged from AsyncEngine.
    """
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    expected_tables = set(ConsoleOrmBase.metadata.tables.keys())
    if not expected_tables.issubset(existing_tables):
        ConsoleOrmBase.metadata.create_all(connection)
        inspector = inspect(connection)
    _migrate_console_projects_and_schedules_sync(
        connection=connection,
        inspector=inspector,
        existing_tables=existing_tables,
    )
    for table_name, drop_stmt in _OBSOLETE_DROP_TABLE_STATEMENTS:
        if table_name in existing_tables:
            connection.execute(drop_stmt)


def _build_async_engine(*, settings: DatabaseSettings) -> tuple[AsyncEngine, str]:
    """Build the configured PostgreSQL AsyncEngine and credential-redacted display URL.

    Args:
        settings: Validated DatabaseSettings instance.
    Return:
        Tuple of (AsyncEngine, redacted display string).
    """
    parsed = make_url(settings.database_url)
    display_target = parsed.render_as_string(hide_password=True)
    raw_search_path = parsed.query.get("search_path")
    search_path = raw_search_path if isinstance(raw_search_path, str) else None
    engine_url = (
        parsed.difference_update_query(["search_path"]) if search_path is not None else parsed
    )
    connect_args: dict[str, dict[str, str]] = (
        {"server_settings": {"search_path": search_path}} if search_path is not None else {}
    )
    engine = create_async_engine(
        engine_url,
        echo=settings.database_echo,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        pool_recycle=1800,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    return (engine, display_target)


class ConsoleDatabase:
    """Application-scoped async database owner managing Console ORM schema and sessions."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
        display_target: str,
    ) -> None:
        """Bind an initialized async engine, session maker, and display target.

        Args:
            engine: SQLAlchemy AsyncEngine instance.
            session_factory: Async session factory bound to engine.
            display_target: Password-redacted database URL string.
        Return:
            None.
        """
        self._engine = engine
        self._session_factory = session_factory
        self._display_target = display_target
        self._schema_lock = asyncio.Lock()
        self._schema_ready = False

    @classmethod
    def from_settings(cls, *, settings: DatabaseSettings) -> ConsoleDatabase:
        """Create a ConsoleDatabase from validated DatabaseSettings.

        Args:
            settings: Gateway PostgreSQL database configuration settings.
        Return:
            Configured ConsoleDatabase owner.
        """
        engine, display_target = _build_async_engine(settings=settings)
        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        result = cls(
            engine=engine,
            session_factory=session_factory,
            display_target=display_target,
        )
        return result

    def display_target(self) -> str:
        """Return the credential-redacted database URL string.

        Args:
            None.
        Return:
            Sanitized SQLAlchemy target string.
        """
        result = self._display_target
        return result

    async def ensure_schema(self) -> None:
        """Create all Console ORM tables and converge legacy schemas idempotently on first DB access.

        Args:
            None.
        Return:
            None.
        """
        if self._schema_ready:
            return
        async with self._schema_lock:
            if not self._schema_ready:
                async with self._engine.begin() as connection:
                    await connection.run_sync(_ensure_console_schema_sync)
                self._schema_ready = True

    async def check_connection(self) -> None:
        """Check that the configured database can answer a read-only statement.

        Args:
            None.
        Return:
            None when the database responds.
        """
        async with asyncio.timeout(2), self._engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    def create_session(self) -> AsyncSession:
        """Create a fresh request-scoped AsyncSession.

        Args:
            None.
        Return:
            Uncommitted AsyncSession instance.
        """
        result = self._session_factory()
        return result

    async def dispose(self) -> None:
        """Dispose the underlying async connection pool on application shutdown.

        Args:
            None.
        Return:
            None.
        """
        await self._engine.dispose()
