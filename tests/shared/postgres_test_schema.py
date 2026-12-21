"""Ephemeral PostgreSQL schema isolation helpers for Gateway unit and integration tests."""

import asyncio
import atexit
import logging
import os
import re
import threading
from collections import deque
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from types import TracebackType
from uuid import uuid4

import asyncpg
from sqlalchemy.engine import make_url

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://heterarchy:heterarchy@127.0.0.1:5433/heterarchy_console_test"
)
DEFAULT_TEST_REDIS_URL = "redis://127.0.0.1:6379/0"

_TEST_SCHEMA_PREFIX = "t_"
_TEST_SCHEMA_PATTERN = re.compile(r"^t_[0-9a-f]{12}\Z")
_LOGGER = logging.getLogger(__name__)

type SqlScalar = str | int | float | bool | None

_ACTIVE_TEST_SCHEMAS: dict[tuple[str, str], None] = {}
_CREATED_TEST_SCHEMAS: set[tuple[str, str]] = set()
_IDLE_POOLED_SCHEMAS: dict[str, deque[str]] = {}
_SCHEMA_LOCK = threading.Lock()
_STARTUP_SWEEP_DONE: set[str] = set()
_LOCK_CONN_THREAD: threading.Thread | None = None
_LOCK_LOOP: asyncio.AbstractEventLoop | None = None
_LOCK_CONNS: dict[str, asyncpg.Connection] = {}
_LOCK_READY = threading.Event()


def _ensure_lock_loop() -> asyncio.AbstractEventLoop:
    """Start the dedicated background event loop holding schema advisory locks."""
    global _LOCK_CONN_THREAD, _LOCK_LOOP
    with _SCHEMA_LOCK:
        if (
            _LOCK_LOOP is not None
            and _LOCK_CONN_THREAD is not None
            and _LOCK_CONN_THREAD.is_alive()
        ):
            return _LOCK_LOOP
        _LOCK_READY.clear()

        def _runner() -> None:
            global _LOCK_LOOP
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _LOCK_LOOP = loop
            _LOCK_READY.set()
            loop.run_forever()

        thread = threading.Thread(target=_runner, name="gw-pg-schema-locks", daemon=True)
        thread.start()
        _LOCK_CONN_THREAD = thread
    _LOCK_READY.wait(timeout=5.0)
    if _LOCK_LOOP is None:
        raise RuntimeError("Failed to start PostgreSQL test schema lock event loop")
    return _LOCK_LOOP


async def _acquire_advisory_lock_on_loop(*, dsn: str, schema_name: str) -> None:
    """Acquire a process-lifetime PostgreSQL session advisory lock for one test schema."""
    conn = _LOCK_CONNS.get(dsn)
    if conn is None or conn.is_closed():
        conn = await asyncpg.connect(dsn)
        _LOCK_CONNS[dsn] = conn
    locked = await conn.fetchval(
        "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
        schema_name,
    )
    if not locked:
        raise RuntimeError(f"Advisory lock already held for test schema {schema_name!r}")


async def _release_advisory_lock_on_loop(*, dsn: str, schema_name: str) -> None:
    """Release a previously acquired PostgreSQL session advisory lock for one test schema."""
    conn = _LOCK_CONNS.get(dsn)
    if conn is None or conn.is_closed():
        return
    await conn.fetchval(
        "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
        schema_name,
    )


async def _sweep_stale_schemas_once(*, dsn: str) -> None:
    """Drop unlocked orphaned ``t_*`` / ``gw_pg_test_*`` schemas once per process per DSN."""
    with _SCHEMA_LOCK:
        if dsn in _STARTUP_SWEEP_DONE:
            return
        _STARTUP_SWEEP_DONE.add(dsn)
    try:
        conn = await asyncpg.connect(dsn)
    except Exception:
        return
    try:
        rows = await conn.fetch(
            "SELECT nspname FROM pg_catalog.pg_namespace "
            "WHERE nspname LIKE 't\\_%' ESCAPE '\\' "
            "   OR nspname LIKE 'gw\\_pg\\_test\\_%' ESCAPE '\\' "
            "ORDER BY nspname LIMIT 250"
        )
        for row in rows:
            schema_name = str(row["nspname"])
            locked = await conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                schema_name,
            )
            if not locked:
                continue
            try:
                active_refs = await conn.fetchval(
                    "SELECT COUNT(*) FROM pg_catalog.pg_stat_activity "
                    "WHERE datname = current_database() "
                    "  AND pid <> pg_backend_pid() "
                    "  AND query LIKE $1",
                    f"%{schema_name}%",
                )
                if int(active_refs or 0) == 0:
                    await conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            finally:
                await conn.fetchval(
                    "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                    schema_name,
                )
    except Exception:
        _LOGGER.debug("Skipping PostgreSQL stale test schema sweep")
    finally:
        await conn.close()


def default_test_database_url() -> str:
    """Resolve the dedicated PostgreSQL test database URL from environment or local default."""
    raw = os.environ.get("GATEWAY_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL).strip()
    return raw or DEFAULT_TEST_DATABASE_URL


def default_test_redis_url() -> str:
    """Resolve the test Redis URL from environment or local default."""
    raw = os.environ.get("GATEWAY_TEST_REDIS_URL", DEFAULT_TEST_REDIS_URL).strip()
    return raw or DEFAULT_TEST_REDIS_URL


def allocate_test_schema_name() -> str:
    """Allocate a unique, valid PostgreSQL schema identifier for one isolated test."""
    return f"{_TEST_SCHEMA_PREFIX}{uuid4().hex[:12]}"


def build_test_database_url(
    *,
    schema_name: str | None = None,
    base_url: str | None = None,
) -> tuple[str, str]:
    """Attach an isolated ephemeral ``search_path`` query parameter to the test PostgreSQL URL."""
    resolved_schema = schema_name if schema_name is not None else allocate_test_schema_name()
    if not _TEST_SCHEMA_PATTERN.fullmatch(resolved_schema):
        raise ValueError(f"Unsupported ephemeral test schema name: {resolved_schema!r}")
    parsed = make_url(base_url if base_url is not None else default_test_database_url())
    scoped = parsed.update_query_dict({"search_path": resolved_schema})
    return scoped.render_as_string(hide_password=False), resolved_schema


def _extract_test_schema_target(*, database_url: str) -> tuple[str, str] | None:
    """Return ``(asyncpg_dsn, schema_name)`` when ``database_url`` targets an ephemeral test schema."""
    parsed = make_url(database_url)
    if parsed.drivername != "postgresql+asyncpg":
        return None
    raw_schema = parsed.query.get("search_path")
    if not isinstance(raw_schema, str) or not _TEST_SCHEMA_PATTERN.fullmatch(raw_schema):
        return None
    dsn_url = parsed.set(drivername="postgresql").difference_update_query(["search_path"])
    return dsn_url.render_as_string(hide_password=False), raw_schema


def _run_coro_sync[ResultT](coro: Coroutine[None, None, ResultT]) -> ResultT:
    """Run one async coroutine synchronously, safely handling active event loops."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def ensure_test_schema(*, database_url: str) -> str | None:
    """Create the ephemeral PostgreSQL schema referenced by ``database_url`` idempotently."""
    target = _extract_test_schema_target(database_url=database_url)
    if target is None:
        return None
    dsn, schema_name = target
    with _SCHEMA_LOCK:
        if target in _CREATED_TEST_SCHEMAS:
            return schema_name
    await _sweep_stale_schemas_once(dsn=dsn)
    loop = _ensure_lock_loop()
    await asyncio.wrap_future(
        asyncio.run_coroutine_threadsafe(
            _acquire_advisory_lock_on_loop(dsn=dsn, schema_name=schema_name),
            loop,
        )
    )
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
    except BaseException:
        await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(
                _release_advisory_lock_on_loop(dsn=dsn, schema_name=schema_name),
                loop,
            )
        )
        raise
    finally:
        await conn.close()
    with _SCHEMA_LOCK:
        _CREATED_TEST_SCHEMAS.add(target)
        _ACTIVE_TEST_SCHEMAS[target] = None
    return schema_name


async def drop_test_schema(*, database_url: str) -> None:
    """Drop the ephemeral PostgreSQL schema referenced by ``database_url`` if present."""
    target = _extract_test_schema_target(database_url=database_url)
    if target is None:
        return
    dsn, schema_name = target
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
    finally:
        await conn.close()
    if _LOCK_LOOP is not None and _LOCK_LOOP.is_running():
        try:
            await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(
                    _release_advisory_lock_on_loop(dsn=dsn, schema_name=schema_name),
                    _LOCK_LOOP,
                )
            )
        except Exception:
            _LOGGER.debug("Skipping advisory unlock for dropped schema %s", schema_name)
    with _SCHEMA_LOCK:
        _CREATED_TEST_SCHEMAS.discard(target)
        _ACTIVE_TEST_SCHEMAS.pop(target, None)


async def acquire_pooled_test_schema(*, base_url: str | None = None) -> str:
    """Check out an isolated warm ephemeral PostgreSQL schema URL for one test builder."""
    raw_base = base_url if base_url is not None else default_test_database_url()
    parsed = make_url(raw_base).difference_update_query(["search_path"])
    clean_base = parsed.render_as_string(hide_password=False)
    dsn = parsed.set(drivername="postgresql").render_as_string(hide_password=False)
    reused_schema: str | None = None
    with _SCHEMA_LOCK:
        idle = _IDLE_POOLED_SCHEMAS.get(dsn)
        if idle:
            reused_schema = idle.popleft()
    if reused_schema is not None:
        scoped_url, _ = build_test_database_url(schema_name=reused_schema, base_url=clean_base)
        return scoped_url
    fresh_url, _ = build_test_database_url(base_url=clean_base)
    await ensure_test_schema(database_url=fresh_url)
    return fresh_url


async def release_pooled_test_schema(*, database_url: str) -> None:
    """Truncate all tables in a checked-out schema and return it to the idle pool."""
    target = _extract_test_schema_target(database_url=database_url)
    if target is None:
        return
    dsn, schema_name = target
    try:
        conn = await asyncpg.connect(dsn)
        try:
            records = await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = $1 ORDER BY tablename",
                schema_name,
            )
            table_names = [str(row["tablename"]) for row in records]
            if table_names:
                quoted = ", ".join(f'"{schema_name}"."{name}"' for name in table_names)
                await conn.execute(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")
        finally:
            await conn.close()
    except Exception:
        _LOGGER.debug("Dropping unhealthy pooled test schema %s", schema_name)
        await drop_test_schema(database_url=database_url)
        return
    with _SCHEMA_LOCK:
        if target in _ACTIVE_TEST_SCHEMAS:
            _IDLE_POOLED_SCHEMAS.setdefault(dsn, deque()).append(schema_name)


async def execute_in_test_schema(
    *,
    database_url: str,
    sql: str,
    args: tuple[SqlScalar, ...] = (),
) -> None:
    """Execute one SQL statement directly inside the ephemeral schema of ``database_url``."""
    target = _extract_test_schema_target(database_url=database_url)
    if target is None:
        raise ValueError("execute_in_test_schema requires an ephemeral test schema database_url")
    dsn, schema_name = target
    await ensure_test_schema(database_url=database_url)
    conn = await asyncpg.connect(dsn, server_settings={"search_path": schema_name})
    try:
        await conn.execute(sql, *args)
    finally:
        await conn.close()


async def fetch_rows_in_test_schema(
    *,
    database_url: str,
    sql: str,
    args: tuple[SqlScalar, ...] = (),
) -> list[tuple[SqlScalar, ...]]:
    """Fetch rows directly inside the ephemeral schema of ``database_url``."""
    target = _extract_test_schema_target(database_url=database_url)
    if target is None:
        raise ValueError("fetch_rows_in_test_schema requires an ephemeral test schema database_url")
    dsn, schema_name = target
    await ensure_test_schema(database_url=database_url)
    conn = await asyncpg.connect(dsn, server_settings={"search_path": schema_name})
    try:
        records = await conn.fetch(sql, *args)
    finally:
        await conn.close()
    rows: list[tuple[SqlScalar, ...]] = []
    for record in records:
        values: list[SqlScalar] = []
        for idx in range(len(record)):
            raw_val = record[idx]
            if isinstance(raw_val, (str, int, float, bool)) or raw_val is None:
                values.append(raw_val)
            else:
                values.append(str(raw_val))
        rows.append(tuple(values))
    return rows


class IsolatedPostgresSchema:
    """Sync and async context manager owning one disposable PostgreSQL test schema."""

    def __init__(self, *, base_url: str | None = None) -> None:
        self.database_url, self.schema_name = build_test_database_url(base_url=base_url)

    def create_sync(self) -> None:
        """Create the owned ephemeral PostgreSQL schema synchronously."""
        _run_coro_sync(ensure_test_schema(database_url=self.database_url))

    def drop_sync(self) -> None:
        """Drop the owned ephemeral PostgreSQL schema synchronously."""
        _run_coro_sync(drop_test_schema(database_url=self.database_url))

    def execute_sync(self, *, sql: str, args: tuple[SqlScalar, ...] = ()) -> None:
        """Execute one statement synchronously in this schema."""
        _run_coro_sync(execute_in_test_schema(database_url=self.database_url, sql=sql, args=args))

    def fetch_rows_sync(
        self,
        *,
        sql: str,
        args: tuple[SqlScalar, ...] = (),
    ) -> list[tuple[SqlScalar, ...]]:
        """Fetch rows synchronously in this schema."""
        return _run_coro_sync(
            fetch_rows_in_test_schema(database_url=self.database_url, sql=sql, args=args)
        )

    async def create(self) -> None:
        """Create the owned ephemeral PostgreSQL schema asynchronously."""
        await ensure_test_schema(database_url=self.database_url)

    async def drop(self) -> None:
        """Drop the owned ephemeral PostgreSQL schema asynchronously."""
        await drop_test_schema(database_url=self.database_url)

    async def execute(self, *, sql: str, args: tuple[SqlScalar, ...] = ()) -> None:
        """Execute one statement asynchronously in this schema."""
        await execute_in_test_schema(database_url=self.database_url, sql=sql, args=args)

    async def fetch_rows(
        self,
        *,
        sql: str,
        args: tuple[SqlScalar, ...] = (),
    ) -> list[tuple[SqlScalar, ...]]:
        """Fetch rows asynchronously in this schema."""
        return await fetch_rows_in_test_schema(database_url=self.database_url, sql=sql, args=args)

    def __enter__(self) -> IsolatedPostgresSchema:
        self.create_sync()
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: TracebackType | None,
    ) -> None:
        self.drop_sync()

    async def __aenter__(self) -> IsolatedPostgresSchema:
        await self.create()
        return self

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: TracebackType | None,
    ) -> None:
        await self.drop()


async def _drop_grouped_schemas(*, targets: list[tuple[str, str]]) -> None:
    """Drop remaining ephemeral schemas grouped by base DSN at process exit."""
    by_dsn: dict[str, list[str]] = {}
    for dsn, schema_name in targets:
        by_dsn.setdefault(dsn, []).append(schema_name)
    for dsn, schemas in by_dsn.items():
        try:
            conn = await asyncpg.connect(dsn)
        except Exception:
            _LOGGER.debug("Skipping PostgreSQL test schema cleanup for unreachable DSN")
            continue
        try:
            for schema_name in schemas:
                await conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
        finally:
            await conn.close()


def _cleanup_remaining_test_schemas() -> None:
    """Best-effort atexit sweeper dropping any ephemeral schemas not closed by callers."""
    with _SCHEMA_LOCK:
        remaining = list(_ACTIVE_TEST_SCHEMAS.keys())
        _ACTIVE_TEST_SCHEMAS.clear()
        _CREATED_TEST_SCHEMAS.clear()
        _IDLE_POOLED_SCHEMAS.clear()
    if not remaining:
        return
    try:
        asyncio.run(_drop_grouped_schemas(targets=remaining))
    except Exception:
        return


atexit.register(_cleanup_remaining_test_schemas)
