from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, ClassVar
from uuid import UUID

import pytest
from pydantic import Field, ValidationError

from app.shared.base_schema import StrictRootSchemaModel, StrictSchemaModel
from app.shared.exception import (
    ForgeErrorResponse,
    ForgeExcept,
    OrchestrationErrorResponse,
    OrchestrationExcept,
)
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.gateway_settings import (
    GatewayRuntimeSettings,
    GatewayServerSettings,
    GatewaySettings,
    LocalAuthDisabled,
)
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from tests.shared.gateway_test_builder import GatewaySettingsBuilder


def test_settings_boundaries_reject_missing_and_invalid_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_key in (
        "GATEWAY_FORGE_BASE_URL",
        "GATEWAY_ORCHESTRATION_BASE_URL",
        "GATEWAY_HTTP_TIMEOUT_SECONDS",
        "GATEWAY_MAX_CONNECTIONS",
        "GATEWAY_MAX_KEEPALIVE_CONNECTIONS",
        "GATEWAY_TRACE_CAPACITY",
        "GATEWAY_GLOBAL_SKILL_ROOTS",
        "GATEWAY_PLUGIN_SKILL_ROOTS",
        "GATEWAY_HOST",
        "GATEWAY_PORT",
        "GATEWAY_DATABASE_URL",
        "GATEWAY_DATABASE_POOL_SIZE",
        "GATEWAY_DATABASE_MAX_OVERFLOW",
        "GATEWAY_DATABASE_POOL_TIMEOUT_SECONDS",
        "GATEWAY_DATABASE_ECHO",
    ):
        monkeypatch.delenv(env_key, raising=False)

    invalid_cases: dict[
        str,
        Callable[
            [],
            ForgeSettings
            | OrchestrationSettings
            | GatewayRuntimeSettings
            | GatewayServerSettings
            | DatabaseSettings
            | GatewaySettings,
        ],
    ] = {
        "missing_forge": lambda: ForgeSettings(_env_file=None),
        "missing_orchestration": lambda: OrchestrationSettings(_env_file=None),
        "missing_runtime": lambda: GatewayRuntimeSettings(_env_file=None),
        "missing_server": lambda: GatewayServerSettings(_env_file=None),
        "missing_database": lambda: DatabaseSettings(_env_file=None),
        "empty_composed": lambda: GatewaySettings.model_validate({}),
        "database_bad_scheme": lambda: (
            GatewaySettingsBuilder().with_database_url("mysql+aiomysql://localhost/db").build()
        ),
        "database_sqlite_memory_rejected": lambda: (
            GatewaySettingsBuilder().with_database_url("sqlite+aiosqlite:///:memory:").build()
        ),
        "database_sqlite_file_rejected": lambda: (
            GatewaySettingsBuilder()
            .with_database_url("sqlite+aiosqlite:///tmp/console.sqlite3")
            .build()
        ),
        "database_pg_missing_db": lambda: (
            GatewaySettingsBuilder().with_database_url("postgresql+asyncpg://localhost").build()
        ),
        "database_pg_invalid_search_path": lambda: (
            GatewaySettingsBuilder()
            .with_database_url(
                "postgresql+asyncpg://heterarchy:heterarchy@127.0.0.1:5433/"
                "heterarchy_console_test?search_path=bad;drop"
            )
            .build()
        ),
        "forge_credentials_url": lambda: (
            GatewaySettingsBuilder()
            .with_forge_base_url("https://user:pass@forge.example.test/api/v1")
            .build()
        ),
        "forge_wrong_api_path": lambda: (
            GatewaySettingsBuilder()
            .with_forge_base_url("https://forge.example.test/api/v2")
            .build()
        ),
        "forge_encoded_api_path": lambda: (
            GatewaySettingsBuilder()
            .with_forge_base_url("https://forge.example.test/api%2Fv1")
            .build()
        ),
        "orchestration_bad_scheme": lambda: (
            GatewaySettingsBuilder()
            .with_orchestration_base_url("ftp://orchestration.example.test/api/v1")
            .build()
        ),
        "orchestration_wrong_api_path": lambda: (
            GatewaySettingsBuilder()
            .with_orchestration_base_url("https://orchestration.example.test/api/v1")
            .build()
        ),
        "keepalive_exceeds_pool": lambda: (
            GatewaySettingsBuilder()
            .with_connection_pool(max_connections=10, max_keepalive=20)
            .build()
        ),
        "blank_server_host": lambda: GatewaySettingsBuilder().with_host("   ").build_server(),
        "blank_global_skill_root": lambda: (
            GatewaySettingsBuilder().with_global_skill_roots(("   ",)).build()
        ),
        "nul_plugin_skill_root": lambda: (
            GatewaySettingsBuilder().with_plugin_skill_roots(("/opt/skills/a\x00b",)).build()
        ),
        "too_many_global_skill_roots": lambda: (
            GatewaySettingsBuilder()
            .with_global_skill_roots(tuple(f"/opt/skills/root-{index}" for index in range(17)))
            .build()
        ),
        "daemon_enabled_without_local_auth": lambda: (
            GatewaySettingsBuilder()
            .with_schedule_daemon_execution(enabled=True)
            .with_local_auth(config=LocalAuthDisabled(mode="disabled"))
            .build_runtime()
        ),
        "public_origin_loopback_rejected": lambda: (
            GatewaySettingsBuilder().with_public_origin("https://127.0.0.1").build_runtime()
        ),
        "excluded_build_root_relative_rejected": lambda: (
            GatewaySettingsBuilder().with_excluded_build_root("relative/path").build_runtime()
        ),
        "excluded_build_root_single_dot_rejected": lambda: (
            GatewaySettingsBuilder().with_excluded_build_root("/srv/./build").build_runtime()
        ),
        "console_media_dir_under_excluded_root": lambda: (
            GatewaySettingsBuilder()
            .with_excluded_build_root("/Volumes/256.SSD/RustBuild")
            .with_console_media_dir(Path("/Volumes/256.SSD/RustBuild/media"))
            .build_runtime()
        ),
    }

    for builder in invalid_cases.values():
        with pytest.raises(ValidationError):
            builder()


def test_exception_response_contracts_preserve_correlations() -> None:
    for model in (ForgeErrorResponse, OrchestrationErrorResponse):
        with pytest.raises(ValidationError):
            model.model_validate({"code": "fail", "message": "failed", "retryable": False})

    correlation_id = UUID("11111111-1111-1111-1111-111111111111")
    forge_error = ForgeExcept(
        502,
        "forge_down",
        "Forge failed",
        retryable=True,
        request_id=correlation_id,
    ).to_forge_error_response()
    orchestration_error = OrchestrationExcept(
        502,
        "orchestration_down",
        "Orchestration failed",
        retryable=False,
        workspace_id=correlation_id,
    ).to_orchestration_error_response()
    assert forge_error.request_id == correlation_id
    assert orchestration_error.workspace_id == correlation_id


def test_strict_schema_model_parses_json_datetime_and_rejects_default_factory() -> None:
    class TimedSchema(StrictSchemaModel):
        created_at: Annotated[datetime, Field(description="Source creation timestamp.")]

    parsed = TimedSchema.model_validate_json('{"created_at":"2026-09-28T09:30:00Z"}')
    assert parsed.created_at == datetime(2026, 9, 28, 9, 30, 0, tzinfo=UTC)

    with pytest.raises(TypeError):

        class InvalidFactorySchema(StrictSchemaModel):
            items: list[str] = Field(default_factory=list)

    class RequiredNullableSchema(StrictSchemaModel):
        nullable_value: Annotated[str | None, Field(description="Required nullable value.")]

    assert RequiredNullableSchema.model_validate({"nullable_value": None}).nullable_value is None
    with pytest.raises(ValidationError):
        RequiredNullableSchema.model_validate({})

    with pytest.raises(TypeError):

        class InvalidNullableDefaultSchema(StrictSchemaModel):
            nullable_value: Annotated[
                str | None,
                Field(description="Nullable value with a prohibited implicit default."),
            ] = None

    with pytest.raises(TypeError):

        class MarkerCannotBypassDefaultSchema(StrictSchemaModel):
            _ALLOW_QUERY_OMISSION: ClassVar[bool] = True
            nullable_value: Annotated[
                str | None,
                Field(description="Ordinary schema field with a prohibited implicit default."),
            ] = None

    with pytest.raises(TypeError):

        class InvalidRootDefaultSchema(StrictRootSchemaModel[str | None]):
            root: Annotated[str | None, Field(description="Required nullable root value.")] = None


def test_runner_url_defaults_env_alias_and_loopback_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HETERARCHY_RUNNER_URL", raising=False)
    monkeypatch.delenv("GATEWAY_RUNNER_URL", raising=False)
    monkeypatch.delenv("ALEXANDRIA_API_URL", raising=False)
    monkeypatch.delenv("GATEWAY_ALEXANDRIA_API_URL", raising=False)
    default_runtime = GatewaySettingsBuilder().build_runtime()
    assert default_runtime.runner_url == "http://127.0.0.1:8800"
    assert default_runtime.alexandria_api_url == "http://127.0.0.1:8000"

    monkeypatch.setenv("HETERARCHY_RUNNER_URL", "http://localhost:8899/")
    monkeypatch.setenv("ALEXANDRIA_API_URL", "http://127.0.0.1:8011/")
    env_runtime = GatewayRuntimeSettings(
        _env_file=None,
        schedule_daemon_execution_enabled=False,
        mcp_require_oauth=False,
        http_timeout_seconds=5.0,
        max_connections=10,
        max_keepalive_connections=5,
        trace_capacity=20,
        global_skill_roots=[],
        plugin_skill_roots=[],
        local_auth=LocalAuthDisabled(mode="disabled"),
        redis_url="redis://127.0.0.1:6379/0",
    )
    assert env_runtime.runner_url == "http://localhost:8899"
    assert env_runtime.alexandria_api_url == "http://127.0.0.1:8011"

    for bad_url in (
        "https://runner.example.test",
        "http://127.0.0.1:8800/api/v1",
        "http://user:pass@127.0.0.1:8800",
    ):
        with pytest.raises(ValidationError):
            GatewaySettingsBuilder().with_runner_url(bad_url).build_runtime()

    for bad_alexandria in (
        "ftp://127.0.0.1:8000",
        "http://127.0.0.1:8000/obsidian",
        "http://user:pass@127.0.0.1:8000",
    ):
        with pytest.raises(ValidationError):
            GatewaySettingsBuilder().with_alexandria_api_url(bad_alexandria).build_runtime()
