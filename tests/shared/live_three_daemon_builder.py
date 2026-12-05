"""Own isolated native Source daemons for the Gateway live acceptance test."""

import asyncio
import os
import re
import signal
import socket
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

import asyncpg
import httpx
from sqlalchemy.engine import URL, make_url

from app.shared.types.json_contract import decode_json
from tests.shared.postgres_test_schema import (
    IsolatedPostgresSchema,
    default_test_database_url,
    default_test_redis_url,
)

_DEFAULT_ORCHESTRATION_TEST_DATABASE_URL = (
    "postgresql://heterarchy:heterarchy@127.0.0.1:5433/heterarchy_orchestration_test"
)
_ORCHESTRATION_SCHEMA_PATTERN = re.compile(r"^t_orch_[0-9a-f]{12}\Z")
_ORCHESTRATION_DATABASE_PATTERN = re.compile(r"^[a-z0-9_]+_test\Z")
_LOOPBACK_DB_HOSTS: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")

_GATEWAY_ROOT = Path(__file__).resolve().parents[2]
_CI_WORKFLOW = _GATEWAY_ROOT / ".github" / "workflows" / "ci.yml"
_ORCHESTRATION_REPOSITORY = "heterarchy-systems/heterarchy-orchestration"
_HERTERARCHY_ROOT = _GATEWAY_ROOT.parent
_FORGE_ROOT = _HERTERARCHY_ROOT / "heterarchy-forge"
_ORCHESTRATION_ROOT = _HERTERARCHY_ROOT / "heterarchy-orchestration"
_FIXTURE_MANIFEST = (
    _GATEWAY_ROOT / "tests" / "integration" / "fixtures" / "live_three_daemon" / "Cargo.toml"
)
_CODEX_SHIM_DIRECTORY = _FIXTURE_MANIFEST.parent / "bin"
_CODEX_SHIM = _CODEX_SHIM_DIRECTORY / "codex"
_GATEWAY_PORT = 7979
_READY_TIMEOUT_SECONDS = 45.0


def _rust_runtime_paths(*, environ: Mapping[str, str]) -> tuple[Path, Path]:
    """Select the local Rust launcher and shared build root.

    Args:
        environ: Environment providing optional live-test Rust path overrides.
    Return:
        Launcher path and category-rooted Cargo build directory.
    """
    launcher_default = _HERTERARCHY_ROOT / ".codex" / "rust-ssd"
    launcher = Path(environ.get("GATEWAY_LIVE_RUST_LAUNCHER", str(launcher_default)))
    raw_build_root = (
        environ.get("GATEWAY_LIVE_RUST_BUILD_ROOT")
        or environ.get("HETERARCHY_RUST_BUILD_ROOT")
        or "/Volumes/ExternalSSD/RustBuild"
    )
    build_root = Path(raw_build_root)
    if not launcher.is_absolute():
        raise RuntimeError("GATEWAY_LIVE_RUST_LAUNCHER must be an absolute path")
    if not build_root.is_absolute():
        raise RuntimeError("GATEWAY_LIVE_RUST_BUILD_ROOT must be an absolute path")
    result = launcher, build_root
    return result


_RUST_SSD, _RUST_BUILD = _rust_runtime_paths(environ=os.environ)
_FORGE_BINARY = _RUST_BUILD / "forge" / "debug" / "forge-backend"
_FIXTURE_BINARY = _RUST_BUILD / "orchestration" / "debug" / "gateway-live-three-daemon-host"


def _rust_launcher_command(*, launcher: Path) -> list[str]:
    """Build the argv prefix for the local Python or CI shell launcher.

    Args:
        launcher: Configured Rust launcher path.
    Return:
        Executable and optional interpreter arguments for the launcher.
    """
    if launcher.suffix == ".sh":
        result = [str(launcher)]
    else:
        result = [sys.executable, str(launcher)]
    return result


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class LiveThreeDaemonContext:
    """Private runtime identities and credentials for one isolated live test."""

    fixture_root: Path
    gateway_origin: str
    forge_authorization: str = field(repr=False)
    orchestration_authorization: str = field(repr=False)
    workspace_id: str
    workspace_revision: int
    location_id: str
    location_revision: int
    locator: str
    relative_root: str
    activity_id: str
    session_id: str
    coordinator_agent_id: str
    outbox_migration_id: str
    destination_id: str
    operator_principal_id: str
    workspace_root: Path
    worktree_root: Path


@dataclass(slots=True)
class _OwnedProcess:
    """One process group launched and cleaned by this test builder."""

    name: str
    process: asyncio.subprocess.Process
    log_file: BinaryIO
    log_path: Path

    async def stop(self) -> None:
        """Terminate this owned process group and wait for its leader."""
        if self.process.returncode is not None:
            self.log_file.close()
            return
        try:
            os.killpg(self.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(self.process.wait(), timeout=20)
        except TimeoutError:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await asyncio.wait_for(self.process.wait(), timeout=5)
        self.log_file.close()


class LiveThreeDaemonBuilder:
    """Build fixture state and own Forge, Orchestration, and Gateway processes."""

    def __init__(self, fixture_root: Path) -> None:
        """Initialize paths for one pytest-owned scratch tree.

        Args:
            fixture_root: Fresh temporary directory provided by pytest.
        Return:
            None.
        """
        self._fixture_root = fixture_root.resolve()
        self._processes: list[_OwnedProcess] = []
        self._gateway_schema: IsolatedPostgresSchema | None = None
        self._orchestration_schema: tuple[str, str, str] | None = None
        self.context: LiveThreeDaemonContext | None = None

    async def start(self) -> LiveThreeDaemonContext:
        """Prepare source-backed fixture state and start all HTTP services.

        Args:
            None.
        Return:
            Gateway origin and the source fixture identities.
        """
        expected_orchestration_revision = _pinned_ci_source_revision(
            workflow_path=_CI_WORKFLOW,
            repository=_ORCHESTRATION_REPOSITORY,
        )
        await _assert_source_checkout(_FORGE_ROOT, None)
        await _assert_source_checkout(_ORCHESTRATION_ROOT, expected_orchestration_revision)
        _require_loopback_port(_GATEWAY_PORT)
        forge_port = _reserve_loopback_port()
        orchestration_port = _reserve_loopback_port()
        session_authority_port = _reserve_loopback_port()
        assert len({forge_port, orchestration_port, session_authority_port, _GATEWAY_PORT}) == 4

        self._fixture_root.mkdir(mode=0o700, parents=True, exist_ok=False)
        self._fixture_root.chmod(0o700)
        worktree_root = self._fixture_root / "heterarchy-forge-swarm-worktrees"
        worktree_root.mkdir(mode=0o700)
        if not _CODEX_SHIM.is_file() or _CODEX_SHIM.stat().st_mode & 0o022:
            raise RuntimeError("the checked-in Codex fixture is missing or mutable by other users")

        await _build_fixture_host()
        await _run_rust_build(
            _FORGE_ROOT,
            ["build", "--locked", "--offline", "-p", "forge-backend"],
            "forge",
        )
        orchestration_database_url = await self._prepare_orchestration_database_url()
        gateway_database_url = await self._prepare_gateway_database_url()
        seed = await self._seed_source_state(
            forge_port,
            session_authority_port,
            orchestration_database_url,
        )
        operator_authorization = _read_bearer(seed, "operator_bearer_path")
        forge_authorization = _read_bearer(seed, "forge_bearer_path")

        source_environment = _clean_environment()
        source_environment["TMPDIR"] = str(self._fixture_root)
        await self._start_process(
            "forge",
            [_FORGE_BINARY, "serve", Path(_manifest_text(seed, "forge_config_path"))],
            source_environment,
            _FORGE_ROOT,
        )

        orchestration_environment = _clean_environment()
        orchestration_environment.update(
            {
                "TMPDIR": str(self._fixture_root),
                "PATH": f"{_CODEX_SHIM_DIRECTORY}:/usr/bin:/bin",
                "GATEWAY_LIVE_ORCHESTRATION_LISTEN": f"127.0.0.1:{orchestration_port}",
                "GATEWAY_LIVE_SESSION_AUTHORITY_LISTEN": (f"127.0.0.1:{session_authority_port}"),
                "HETERARCHY_ORCHESTRATION_DATABASE_URL": orchestration_database_url,
            }
        )
        await self._start_process(
            "orchestration-fixture-host",
            [_FIXTURE_BINARY, "serve", self._fixture_root],
            orchestration_environment,
            _GATEWAY_ROOT,
        )

        gateway_environment = _clean_environment()
        gateway_environment.update(
            {
                "GATEWAY_FORGE_BASE_URL": f"http://127.0.0.1:{forge_port}/api/v1",
                "GATEWAY_ORCHESTRATION_BASE_URL": f"http://127.0.0.1:{orchestration_port}",
                "GATEWAY_FAILURE_SIMULATION_ENABLED": "false",
                "GATEWAY_HTTP_TIMEOUT_SECONDS": "60.0",
                "GATEWAY_MAX_CONNECTIONS": "100",
                "GATEWAY_MAX_KEEPALIVE_CONNECTIONS": "20",
                "GATEWAY_TRACE_CAPACITY": "100",
                "GATEWAY_GLOBAL_SKILL_ROOTS": "[]",
                "GATEWAY_PLUGIN_SKILL_ROOTS": "[]",
                "GATEWAY_HOST": "127.0.0.1",
                "GATEWAY_PORT": str(_GATEWAY_PORT),
                "GATEWAY_DATABASE_URL": gateway_database_url,
                "GATEWAY_REDIS_URL": os.environ.get(
                    "GATEWAY_REDIS_URL",
                    default_test_redis_url(),
                ),
                "GATEWAY_DATABASE_POOL_SIZE": "5",
                "GATEWAY_DATABASE_MAX_OVERFLOW": "5",
                "GATEWAY_DATABASE_POOL_TIMEOUT_SECONDS": "5.0",
                "GATEWAY_DATABASE_ECHO": "false",
                "TMPDIR": str(self._fixture_root),
            }
        )
        gateway_process = await self._start_process(
            "gateway",
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.bootstrap:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(_GATEWAY_PORT),
                "--loop",
                "asyncio",
                "--http",
                "h11",
                "--workers",
                "1",
                "--limit-concurrency",
                "100",
            ],
            gateway_environment,
            _GATEWAY_ROOT,
        )
        self.context = _live_context(
            self._fixture_root,
            seed,
            operator_authorization,
            forge_authorization,
            worktree_root,
        )
        await self._wait_for_gateway_and_backends(gateway_process)
        result = self.context
        return result

    async def stop(self) -> None:
        """Stop only the process groups and ephemeral schemas created by this test.

        Args:
            None.
        Return:
            None.
        """
        errors: list[str] = []
        for owned in reversed(self._processes):
            try:
                await owned.stop()
            except (OSError, TimeoutError) as error:
                errors.append(f"{owned.name} process group did not stop: {error}")
        self._processes.clear()
        if self._gateway_schema is not None:
            gateway_schema = self._gateway_schema
            self._gateway_schema = None
            try:
                await gateway_schema.drop()
            except Exception as error:
                errors.append(f"Gateway test schema cleanup failed: {error}")
        if self._orchestration_schema is not None:
            admin_dsn, schema_name, _scoped_url = self._orchestration_schema
            self._orchestration_schema = None
            try:
                await _drop_orchestration_test_schema(
                    admin_dsn=admin_dsn,
                    schema_name=schema_name,
                )
            except Exception as error:
                errors.append(f"Orchestration test schema cleanup failed: {error}")
        if errors:
            raise RuntimeError("; ".join(errors))

    async def _prepare_gateway_database_url(self) -> str:
        """Resolve or create an isolated PostgreSQL schema URL for the live Gateway process.

        Args:
            None.
        Return:
            PostgreSQL SQLAlchemy asyncpg URL for Gateway.
        """
        override = os.environ.get("GATEWAY_DATABASE_URL", "").strip()
        if override:
            return override
        schema = IsolatedPostgresSchema()
        await schema.create()
        self._gateway_schema = schema
        return schema.database_url

    async def _prepare_orchestration_database_url(self) -> str:
        """Create an isolated PostgreSQL schema URL in the Orchestration test database.

        Args:
            None.
        Return:
            PostgreSQL connection URL scoped to one ephemeral Orchestration test schema.
        """
        admin_dsn, schema_name, scoped_url = await _create_orchestration_test_schema()
        self._orchestration_schema = (admin_dsn, schema_name, scoped_url)
        return scoped_url

    async def stop_after_reader(self, event_task: asyncio.Task[None] | None) -> None:
        """Cancel the SSE reader and stop services even when it failed.

        Args:
            event_task: Optional reader task owned by the integration test.
        Return:
            None after reader completion and process cleanup.
        """
        try:
            if event_task is not None:
                event_task.cancel()
                try:
                    await event_task
                except asyncio.CancelledError:
                    pass
        finally:
            await self.stop()

    async def _wait_for_gateway_and_backends(
        self,
        gateway_process: asyncio.subprocess.Process,
    ) -> None:
        """Poll all readiness through Gateway URLs only.

        Args:
            gateway_process: Owned uvicorn process whose early exit is fatal.
        Return:
            None after liveness, Orchestration, and Forge respond.
        """
        context = self.context
        if context is None:
            raise RuntimeError("live fixture identities were not initialized")
        deadline = asyncio.get_running_loop().time() + _READY_TIMEOUT_SECONDS
        async with httpx.AsyncClient(base_url=context.gateway_origin, timeout=2.0) as client:
            while asyncio.get_running_loop().time() < deadline:
                if gateway_process.returncode is not None:
                    raise RuntimeError("Gateway exited during loopback startup")
                try:
                    liveness = await client.get("/healthz")
                    if liveness.status_code != 200:
                        await asyncio.sleep(0.2)
                        continue
                    profiles = await client.get(
                        "/orchestrations/profiles",
                        headers={"Authorization": context.orchestration_authorization},
                    )
                    locations = await client.post(
                        "/forges/locations/list",
                        headers={"Authorization": context.forge_authorization},
                        json={
                            "forge_api": 1,
                            "request_id": context.activity_id,
                            "op": "location.list",
                            "payload": {},
                        },
                    )
                    if profiles.status_code == 200 and locations.status_code == 200:
                        profile_payload = decode_json(profiles.content)
                        location_payload = decode_json(locations.content)
                        if isinstance(profile_payload, list) and isinstance(location_payload, dict):
                            result = location_payload.get("result")
                            if isinstance(result, dict) and profiles.is_success:
                                return
                except httpx.HTTPError:
                    await asyncio.sleep(0.2)
                    continue
                await asyncio.sleep(0.2)
        raise RuntimeError("Gateway did not complete upstream readiness checks before timeout")

    async def _seed_source_state(
        self,
        forge_port: int,
        session_authority_port: int,
        orchestration_database_url: str,
    ) -> dict[str, str | int]:
        """Run the typed native Source seeder without sending fixture HTTP requests.

        Args:
            forge_port: Reserved loopback port for the native Forge backend.
            session_authority_port: Embedded Orchestration session authority port.
            orchestration_database_url: Scoped PostgreSQL URL for Orchestration catalogs.
        Return:
            Validated non-secret Source fixture manifest values.
        """
        seed_environment = _clean_environment()
        seed_environment.update(
            {
                "TMPDIR": str(self._fixture_root),
                "GATEWAY_LIVE_FORGE_ADDR": f"127.0.0.1:{forge_port}",
                "GATEWAY_LIVE_SESSION_AUTHORITY_LISTEN": (f"127.0.0.1:{session_authority_port}"),
                "HETERARCHY_ORCHESTRATION_DATABASE_URL": orchestration_database_url,
            }
        )
        output = await _capture_process(
            [_FIXTURE_BINARY, "seed", self._fixture_root],
            working_directory=_GATEWAY_ROOT,
            environment=seed_environment,
            timeout_seconds=60,
        )
        payload = decode_json(output.encode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("native fixture seeder returned a non-object payload")
        manifest: dict[str, str | int] = {}
        for key, value in payload.items():
            if isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool)):
                manifest[key] = value
            else:
                raise RuntimeError(f"native fixture manifest field has invalid type: {key}")
        return manifest

    async def _start_process(
        self,
        name: str,
        command: list[str | Path],
        environment: dict[str, str],
        working_directory: Path,
    ) -> asyncio.subprocess.Process:
        """Start one fixture-owned service process in an isolated process group.

        Args:
            name: Local process label used in safe failure messages.
            command: Exact argv vector without shell evaluation.
            environment: Explicit test-only process environment.
            working_directory: Repository root or the fixture root.
        Return:
            Owned process handle.
        """
        log_path = self._fixture_root / "logs" / f"{name}.log"
        log_path.parent.mkdir(mode=0o700, exist_ok=True)
        log_file = log_path.open("xb")
        try:
            process = await asyncio.create_subprocess_exec(
                *(str(argument) for argument in command),
                cwd=str(working_directory),
                env=environment,
                stdout=log_file,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError:
            log_file.close()
            raise
        self._processes.append(
            _OwnedProcess(name=name, process=process, log_file=log_file, log_path=log_path)
        )
        return process


def _live_context(
    fixture_root: Path,
    seed: dict[str, str | int],
    operator_authorization: str,
    forge_authorization: str,
    worktree_root: Path,
) -> LiveThreeDaemonContext:
    """Map the seeder manifest into typed Gateway request context.

    Args:
        fixture_root: Disposable fixture directory.
        seed: Non-secret native Source setup results.
        operator_authorization: Token issued into the scratch catalog.
        forge_authorization: Forge API token written into the scratch tree.
        worktree_root: Worker directory kept outside RustBuild.
    Return:
        Complete context for Gateway-only lifecycle calls.
    """
    workspace_root = Path(_manifest_text(seed, "forge_root")) / "location" / "workspace-0"
    context = LiveThreeDaemonContext(
        fixture_root=fixture_root,
        gateway_origin=f"http://127.0.0.1:{_GATEWAY_PORT}",
        forge_authorization=forge_authorization,
        orchestration_authorization=operator_authorization,
        workspace_id=_manifest_text(seed, "workspace_id"),
        workspace_revision=_manifest_integer(seed, "workspace_revision"),
        location_id=_manifest_text(seed, "location_id"),
        location_revision=_manifest_integer(seed, "location_revision"),
        locator=_manifest_text(seed, "locator"),
        relative_root=_manifest_text(seed, "relative_root"),
        activity_id=_manifest_text(seed, "activity_id"),
        session_id=_manifest_text(seed, "session_id"),
        coordinator_agent_id=_manifest_text(seed, "coordinator_agent_id"),
        outbox_migration_id=_manifest_text(seed, "outbox_migration_id"),
        destination_id=_manifest_text(seed, "destination_id"),
        operator_principal_id=_manifest_text(seed, "operator_principal_id"),
        workspace_root=workspace_root,
        worktree_root=worktree_root,
    )
    return context


def _manifest_text(seed: dict[str, str | int], field: str) -> str:
    value = seed.get(field)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"native fixture manifest is missing text field {field}")
    return value


def _manifest_integer(seed: dict[str, str | int], field: str) -> int:
    value = seed.get(field)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RuntimeError(f"native fixture manifest is missing integer field {field}")
    return value


def _read_bearer(seed: dict[str, str | int], field: str) -> str:
    path = Path(_manifest_text(seed, field))
    if not path.is_absolute() or not path.is_file():
        raise RuntimeError(f"native fixture bearer file is missing for {field}")
    bearer = path.read_text(encoding="utf-8").strip()
    if not bearer:
        raise RuntimeError(f"native fixture bearer file is malformed for {field}")
    if not bearer.startswith("Bearer "):
        bearer = f"Bearer {bearer}"
    return bearer


def _orchestration_test_base_url() -> str:
    """Resolve the dedicated Orchestration PostgreSQL test database URL.

    Args:
        None.
    Return:
        PostgreSQL connection URL targeting the Orchestration test database.
    """
    raw = os.environ.get(
        "HETERARCHY_ORCHESTRATION_TEST_DATABASE_URL",
        _DEFAULT_ORCHESTRATION_TEST_DATABASE_URL,
    ).strip()
    return raw or _DEFAULT_ORCHESTRATION_TEST_DATABASE_URL


async def _connect_or_provision_orchestration_test_db(
    *,
    parsed: URL,
    admin_dsn: str,
) -> asyncpg.Connection:
    """Connect to the Orchestration test database, provisioning it on loopback if missing.

    Args:
        parsed: Normalized SQLAlchemy URL for the Orchestration test database.
        admin_dsn: Rendered PostgreSQL DSN without ``search_path`` overrides.
    Return:
        Open asyncpg connection targeting the Orchestration test database.
    """
    try:
        return await asyncpg.connect(admin_dsn)
    except asyncpg.InvalidCatalogNameError:
        target_db = parsed.database or ""
        host = (parsed.host or "").lower()
        if (
            not _ORCHESTRATION_DATABASE_PATTERN.fullmatch(target_db)
            or host not in _LOOPBACK_DB_HOSTS
        ):
            raise
        gateway_db = make_url(default_test_database_url()).database
        maintenance_dbs: list[str] = []
        if gateway_db and gateway_db != target_db:
            maintenance_dbs.append(gateway_db)
        if "postgres" not in maintenance_dbs and target_db != "postgres":
            maintenance_dbs.append("postgres")
        provisioned = False
        for maintenance_db in maintenance_dbs:
            maint_dsn = parsed.set(
                drivername="postgresql",
                database=maintenance_db,
            ).render_as_string(hide_password=False)
            try:
                maint_conn = await asyncpg.connect(maint_dsn)
            except asyncpg.PostgresError:
                continue
            try:
                await maint_conn.execute(f'CREATE DATABASE "{target_db}"')
                provisioned = True
                break
            except asyncpg.DuplicateDatabaseError:
                provisioned = True
                break
            finally:
                await maint_conn.close()
        if not provisioned:
            raise
        return await asyncpg.connect(admin_dsn)


async def _create_orchestration_test_schema() -> tuple[str, str, str]:
    """Create one ephemeral schema in ``heterarchy_orchestration_test`` and return its scoped URL.

    Args:
        None.
    Return:
        Tuple of ``(admin_dsn, schema_name, scoped_url)``.
    """
    schema_name = f"t_orch_{uuid4().hex[:12]}"
    if not _ORCHESTRATION_SCHEMA_PATTERN.fullmatch(schema_name):
        raise ValueError(f"Unsupported Orchestration test schema name: {schema_name!r}")
    parsed = make_url(_orchestration_test_base_url()).difference_update_query(
        ["options", "search_path"]
    )
    admin_dsn = parsed.set(drivername="postgresql").render_as_string(hide_password=False)
    scoped_url = (
        parsed.set(drivername="postgresql")
        .update_query_dict({"options": f"-c search_path={schema_name}"})
        .render_as_string(hide_password=False)
    )
    conn = await _connect_or_provision_orchestration_test_db(
        parsed=parsed,
        admin_dsn=admin_dsn,
    )
    try:
        await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
    finally:
        await conn.close()
    return admin_dsn, schema_name, scoped_url


async def _drop_orchestration_test_schema(*, admin_dsn: str, schema_name: str) -> None:
    """Drop one ephemeral Orchestration test schema if present.

    Args:
        admin_dsn: Base PostgreSQL connection string for the test database.
        schema_name: Ephemeral schema identifier created for this fixture.
    Return:
        None after the schema is dropped.
    """
    if not _ORCHESTRATION_SCHEMA_PATTERN.fullmatch(schema_name):
        raise ValueError(f"Refusing to drop unexpected schema name: {schema_name!r}")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
    finally:
        await conn.close()


def _clean_environment() -> dict[str, str]:
    """Create an isolated service environment without inherited credentials.

    Args:
        None.
    Return:
        Minimal environment for loopback test services.
    """
    path = os.environ.get("PATH", "/usr/bin:/bin")
    result = {"PATH": path}
    return result


def _reserve_loopback_port() -> int:
    """Reserve then release one ephemeral IPv4 loopback port.

    Args:
        None.
    Return:
        Available nonzero loopback port selected by the kernel.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        result = int(probe.getsockname()[1])
    return result


def _require_loopback_port(port: int) -> None:
    """Fail clearly if the required Gateway port belongs to another process.

    Args:
        port: Fixed Gateway listen port.
    Return:
        None when the port is available.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", port))


def _pinned_ci_source_revision(*, workflow_path: Path, repository: str) -> str:
    """Read the exact 40-hex commit ref pinned for a Source checkout in CI.

    Args:
        workflow_path: Path to the Gateway CI workflow YAML file.
        repository: Full ``owner/repo`` slug checked out by CI.
    Return:
        Lowercase 40-character hexadecimal commit SHA pinned in the workflow.
    """
    workflow_text = workflow_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^\s*repository:\s*{re.escape(repository)}\s*$\n^\s*ref:\s*([0-9a-fA-F]{{40}})\s*$",
        re.MULTILINE,
    )
    matches = pattern.findall(workflow_text)
    if len(matches) != 1:
        raise RuntimeError(f"CI workflow must pin exactly one 40-hex commit ref for {repository}")
    result = matches[0].lower()
    return result


async def _assert_source_checkout(
    source_root: Path,
    expected_revision: str | None,
) -> None:
    """Require a clean pinned Source checkout before a live contract test.

    Args:
        source_root: Read-only adjacent Source repository.
        expected_revision: Required full or short hex Source commit, or None for clean-only.
    Return:
        None when the Source checkout matches the test contract.
    """
    revision = (
        (
            await _capture_process(
                ["git", "-C", source_root, "rev-parse", "HEAD"],
                working_directory=source_root,
                environment=os.environ.copy(),
                timeout_seconds=10,
            )
        )
        .strip()
        .lower()
    )
    status = await _capture_process(
        ["git", "-C", source_root, "status", "--porcelain"],
        working_directory=source_root,
        environment=os.environ.copy(),
        timeout_seconds=10,
    )
    normalized_expected = expected_revision.lower() if expected_revision is not None else None
    revision_mismatch = normalized_expected is not None and (
        re.fullmatch(r"[0-9a-f]{7,40}", normalized_expected) is None
        or not revision.startswith(normalized_expected)
    )
    if revision_mismatch or status:
        raise RuntimeError(f"live e2e requires clean Source revision {expected_revision}")


async def _build_fixture_host() -> None:
    """Build the Source-backed fixture host under the configured Rust target.

    Args:
        None.
    Return:
        None after Cargo verifies the locked fixture graph.
    """
    await _run_rust_build(
        _ORCHESTRATION_ROOT,
        [
            "build",
            "--locked",
            "--offline",
            "--manifest-path",
            str(_FIXTURE_MANIFEST),
            "--bin",
            "gateway-live-three-daemon-host",
        ],
        "orchestration",
    )


async def _run_rust_build(
    source_root: Path,
    arguments: list[str],
    category: str,
) -> None:
    """Run Cargo with the Gateway uv interpreter and configured build launcher.

    Args:
        source_root: Working Source checkout whose rust-toolchain selects Cargo.
        arguments: Cargo subcommand and explicit package/manifest arguments.
        category: Configured Rust SSD target name.
    Return:
        None after a successful locked build.
    """
    launcher_command = _rust_launcher_command(launcher=_RUST_SSD)
    command = [
        *launcher_command,
        category,
        "cargo",
        *arguments,
    ]
    await _capture_process(
        command,
        working_directory=source_root,
        environment=os.environ.copy(),
        timeout_seconds=900,
    )


async def _capture_process(
    command: list[str | Path],
    *,
    working_directory: Path,
    environment: dict[str, str],
    timeout_seconds: float,
) -> str:
    """Run one bounded owned command and return its standard output.

    Args:
        command: Executable and argument vector, without shell evaluation.
        working_directory: Explicit source or project directory.
        environment: Explicit caller or build environment.
        timeout_seconds: Upper bound before the owned process is terminated.
    Return:
        Decoded standard output from a successful process.
    """
    process = await asyncio.create_subprocess_exec(
        *(str(argument) for argument in command),
        cwd=str(working_directory),
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout_seconds)
    except TimeoutError as error:
        await _terminate_owned_process_group(process)
        raise RuntimeError("Owned build/bootstrap command exceeded its deadline") from error
    except BaseException:
        await _terminate_owned_process_group(process)
        raise
    if process.returncode != 0:
        detail = output.decode("utf-8", errors="replace")[-3000:]
        raise RuntimeError(f"Owned command failed ({process.returncode}): {detail}")
    result = output.decode("utf-8")
    return result


async def _terminate_owned_process_group(process: asyncio.subprocess.Process) -> None:
    """Terminate and reap one interrupted command and its owned process group.

    Args:
        process: Command leader started in its own session.
    Return:
        None after the leader is reaped and its process group is signaled.
    """
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    if process.returncode is None:
        await process.wait()
