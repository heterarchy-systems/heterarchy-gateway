"""Alembic async migration environment for Console PostgreSQL persistence."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.console.database import (  # noqa: F401 - register ORM models on metadata
    console_chat_orm,
    console_hub_orm,
    console_mcp_registry_orm,
    console_memory_orm,
    console_oauth_mcp_orm,
)
from app.console.database.console_orm_base import ConsoleOrmBase
from app.shared.settings_modules.database_settings import DatabaseSettings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = ConsoleOrmBase.metadata


def run_migrations_offline() -> None:
    """Run migrations in offline SQL generation mode."""
    url = DatabaseSettings().database_url
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations inside an active synchronous PostgreSQL connection bridge."""
    connection.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS alembic_version (
                version_num VARCHAR(255) NOT NULL PRIMARY KEY
            )
            """
        )
    )
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine from DatabaseSettings and apply migrations."""
    parsed = make_url(DatabaseSettings().database_url)
    raw_search_path = parsed.query.get("search_path")
    search_path = raw_search_path if isinstance(raw_search_path, str) else None
    engine_url = (
        parsed.difference_update_query(["search_path"]) if search_path is not None else parsed
    )
    connect_args: dict[str, dict[str, str]] = (
        {"server_settings": {"search_path": search_path}} if search_path is not None else {}
    )
    connectable = create_async_engine(
        engine_url,
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )
    async with connectable.begin() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    injected_connection = config.attributes.get("connection")
    if isinstance(injected_connection, Connection):
        do_run_migrations(injected_connection)
    else:
        asyncio.run(run_async_migrations())
