"""Async SQLAlchemy engine, session factory, schema initialization, and meta helpers."""

import asyncio

from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql.elements import TextClause

from app.console.database import (  # noqa: F401 - register ORM tables on ConsoleOrmBase metadata
    console_chat_orm,
    console_governance_orm,
    console_hub_orm,
    console_oauth_mcp_orm,
)
from app.console.database.console_hub_orm import HubMetaORM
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
)


def _ensure_console_schema_sync(connection: Connection) -> None:
    """Create missing Console ORM tables and add missing metadata columns idempotently.

    Args:
        connection: Synchronous SQLAlchemy connection bridged from AsyncEngine.
    Return:
        None.
    """
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    expected_tables = set(ConsoleOrmBase.metadata.tables.keys())
    if not expected_tables.issubset(existing_tables):
        ConsoleOrmBase.metadata.create_all(connection)
    existing_columns = {column["name"] for column in inspector.get_columns("console_item_metadata")}
    for column_name, pg_ddl in _CONSOLE_ITEM_METADATA_COLUMN_MIGRATIONS:
        if column_name not in existing_columns:
            connection.execute(pg_ddl)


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
        """Create all Console ORM tables and migrate columns idempotently on first DB access.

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


async def read_meta_flag(*, session: AsyncSession, key: str) -> bool:
    """Report whether a hub_meta marker key exists.

    Args:
        session: Open async console database session.
        key: Marker key.
    Return:
        True when the marker exists.
    """
    existing = await session.scalar(select(HubMetaORM.key).where(HubMetaORM.key == key))
    result = existing is not None
    return result


async def save_meta_flag(*, session: AsyncSession, key: str) -> None:
    """Persist a hub_meta marker key idempotently.

    Args:
        session: Open async console database session.
        key: Marker key.
    Return:
        None.
    """
    existing = await session.get(HubMetaORM, key)
    if existing is None:
        session.add(HubMetaORM(key=key, value="1"))
    else:
        existing.value = "1"
    await session.flush()
