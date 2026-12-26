"""Immutable gateway runtime, server, and composed settings modules."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import NoDecode

from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.settings_module_enums import SettingsModule
from app.shared.settings_modules.base_settings import (
    GatewayBaseSettings,
    settings_model_config,
)
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.gateway_settings_validators import (
    ensure_media_dir_not_excluded,
    validate_alexandria_origin_url,
    validate_loopback_runner_url,
    validate_optional_absolute_dir,
    validate_optional_excluded_build_root,
    validate_optional_public_origin,
    validate_redis_endpoint_url,
    validate_skill_roots,
)
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json


class LocalAuthDisabled(StrictSchemaModel):
    """Explicitly disables local loopback bearer-token file fallback."""

    mode: Annotated[
        Literal["disabled"],
        Field(description="Local auth directory fallback is disabled."),
    ]


class LocalAuthDirectory(StrictSchemaModel):
    """Explicit local loopback bearer-token directory containing operator/forge token files."""

    mode: Annotated[
        Literal["directory"],
        Field(description="Local auth reads bearer tokens from a verified local directory."),
    ]
    directory: Annotated[
        Path,
        Field(description="Expanded absolute path to the local bearer-token directory."),
    ]

    @field_validator("directory", mode="before")
    @classmethod
    def validate_directory_path(cls, value: Path | str) -> Path:
        """Expand and require a bounded absolute directory path.

        Args:
            value: Raw directory Path or string.
        Return:
            Expanded absolute Path.
        """
        expanded = validate_optional_absolute_dir(value=value, label="local_auth.directory")
        if expanded is None:
            raise ValueError("local_auth.directory must be a non-empty absolute path")
        return expanded


type LocalAuthConfig = Annotated[
    LocalAuthDisabled | LocalAuthDirectory,
    Field(discriminator="mode"),
]


def _parse_local_auth_config(
    *,
    value: LocalAuthConfig | Path | str | JsonValue,
) -> LocalAuthConfig | JsonValue:
    """Normalize env/builder local_auth inputs into a discriminated LocalAuthConfig union.

    Args:
        value: Tagged LocalAuthConfig, dict, Path, string path, JSON string, ``'null'``, or None.
    Return:
        LocalAuthDisabled, LocalAuthDirectory, or raw tagged mapping for strict validation.
    """
    if isinstance(value, (LocalAuthDisabled, LocalAuthDirectory)):
        return value
    if isinstance(value, dict):
        return value
    if value is None:
        return LocalAuthDisabled(mode="disabled")
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.startswith("{"):
            decoded = decode_json(payload=cleaned.encode("utf-8"))
            return decoded
        if cleaned.lower() == "null":
            return LocalAuthDisabled(mode="disabled")
        expanded = validate_optional_absolute_dir(value=cleaned, label="local_auth")
        if expanded is None:
            return LocalAuthDisabled(mode="disabled")
        return LocalAuthDirectory(mode="directory", directory=expanded)
    if isinstance(value, Path):
        expanded = validate_optional_absolute_dir(value=value, label="local_auth")
        if expanded is None:
            return LocalAuthDisabled(mode="disabled")
        return LocalAuthDirectory(mode="directory", directory=expanded)
    raise ValueError("local_auth must be disabled ('null') or an absolute directory path")


class GatewayRuntimeSettings(GatewayBaseSettings):
    """Gateway HTTP pool, diagnostics, and simulation policy from gateway_settings.env."""

    model_config = settings_model_config(
        env_prefix="GATEWAY_",
        module_name=SettingsModule.GATEWAY,
    )

    failure_simulation_enabled: Annotated[
        bool,
        Field(description="Allow X-BFF-Failure simulation headers when explicitly enabled."),
    ]
    schedule_daemon_execution_enabled: Annotated[
        bool,
        Field(
            description="Execute admitted local schedule occurrences directly on the Gateway lifespan daemon."
        ),
    ]
    mcp_require_oauth: Annotated[
        bool,
        Field(
            description="Require active OAuth bearer tokens on local direct /mcp JSON-RPC requests."
        ),
    ]
    http_timeout_seconds: Annotated[
        float,
        Field(description="Default outbound HTTP request timeout in seconds.", gt=0.0, le=120.0),
    ]
    max_connections: Annotated[
        int,
        Field(description="Maximum pooled outbound HTTP connections.", ge=1, le=1000),
    ]
    max_keepalive_connections: Annotated[
        int,
        Field(description="Maximum kept-alive outbound HTTP connections.", ge=0, le=500),
    ]
    trace_capacity: Annotated[
        int,
        Field(description="Maximum retained in-memory diagnostic trace snapshots.", ge=1, le=10000),
    ]
    global_skill_roots: Annotated[
        list[str],
        Field(description="Configured safe local user skill root directories."),
    ]
    plugin_skill_roots: Annotated[
        list[str],
        Field(description="Configured safe local plugin skill root directories."),
    ]
    broker_probe_loopback_host: Annotated[
        Literal["host.docker.internal"] | None,
        Field(description="Compose-only probe host for configured loopback Broker endpoints."),
    ] = None
    runtime_log_dir: Annotated[
        Path | None, Field(description="Directory of local daemon logs.")
    ] = None
    runtime_log_file: Annotated[
        Path | None, Field(description="Optional Gateway file log mirrored from Uvicorn.")
    ] = None
    orchestration_log_filename: Annotated[
        Literal["orchestration.log", "orchestration-managed.log"] | None,
        Field(description="Log filename for the running local Orchestration daemon."),
    ] = None
    local_auth: Annotated[
        LocalAuthConfig,
        NoDecode,
        Field(
            validation_alias=AliasChoices(
                "GATEWAY_LOCAL_AUTH",
                "GATEWAY_LOCAL_AUTH_FALLBACK_DIR",
                "local_auth",
                "local_auth_fallback_dir",
            ),
            description="Discriminated local loopback bearer-token config (disabled or directory).",
        ),
    ]
    public_origin: Annotated[
        str | None,
        Field(description="Optional default HTTPS public origin (GATEWAY_PUBLIC_ORIGIN)."),
    ] = None
    excluded_build_root: Annotated[
        str | None,
        Field(
            validation_alias=AliasChoices(
                "HETERARCHY_EXCLUDED_BUILD_ROOT",
                "GATEWAY_EXCLUDED_BUILD_ROOT",
                "excluded_build_root",
            ),
            description="Optional excluded external build root directory path.",
        ),
    ] = None
    rust_build_root: Annotated[
        str | None,
        Field(
            validation_alias=AliasChoices(
                "HETERARCHY_RUST_BUILD_ROOT",
                "GATEWAY_RUST_BUILD_ROOT",
                "rust_build_root",
            ),
            description="Optional excluded external Rust build root directory path.",
        ),
    ] = None
    console_media_dir: Annotated[
        Path | None,
        Field(
            description="Optional staged raster media directory override (GATEWAY_CONSOLE_MEDIA_DIR)."
        ),
    ] = None
    runner_url: Annotated[
        str,
        Field(
            validation_alias=AliasChoices(
                "HETERARCHY_RUNNER_URL",
                "GATEWAY_RUNNER_URL",
                "runner_url",
            ),
            description="Loopback origin for the local heterarchy-runner daemon.",
        ),
    ]
    alexandria_api_url: Annotated[
        str,
        Field(
            validation_alias=AliasChoices(
                "ALEXANDRIA_API_URL",
                "GATEWAY_ALEXANDRIA_API_URL",
                "alexandria_api_url",
            ),
            description="Origin URL for the Alexandria HTTP API.",
        ),
    ]
    redis_url: Annotated[
        str,
        Field(
            validation_alias=AliasChoices(
                "HETERARCHY_REDIS_URL",
                "GATEWAY_REDIS_URL",
                "redis_url",
            ),
            description="Redis TCP URL for Console notification Pub/Sub and 3-day TTL storage.",
        ),
    ]

    @field_validator("local_auth", mode="before")
    @classmethod
    def validate_gateway_local_auth(
        cls,
        value: LocalAuthConfig | Path | str | JsonValue,
    ) -> LocalAuthConfig | JsonValue:
        """Validate and normalize discriminated local_auth configuration.

        Args:
            value: Raw LocalAuthConfig, Path, directory string, ``'null'``, or None.
        Return:
            Discriminated LocalAuthDisabled or LocalAuthDirectory config.
        """
        result = _parse_local_auth_config(value=value)
        return result

    @field_validator("public_origin", mode="before")
    @classmethod
    def validate_gateway_public_origin(cls, value: str | None) -> str | None:
        """Fail fast on invalid GATEWAY_PUBLIC_ORIGIN values at startup.

        Args:
            value: Raw public origin string or None.
        Return:
            Normalized HTTPS public origin or None.
        """
        result = validate_optional_public_origin(value=value)
        return result

    @field_validator("excluded_build_root", mode="before")
    @classmethod
    def validate_gateway_excluded_build_root(cls, value: str | None) -> str | None:
        """Fail fast on malformed excluded build root paths at startup.

        Args:
            value: Raw excluded build root string or None.
        Return:
            Normalized POSIX path or None.
        """
        result = validate_optional_excluded_build_root(value=value, label="excluded_build_root")
        return result

    @field_validator("rust_build_root", mode="before")
    @classmethod
    def validate_gateway_rust_build_root(cls, value: str | None) -> str | None:
        """Fail fast on malformed Rust build root paths at startup.

        Args:
            value: Raw Rust build root string or None.
        Return:
            Normalized POSIX path or None.
        """
        result = validate_optional_excluded_build_root(value=value, label="rust_build_root")
        return result

    @field_validator("console_media_dir", mode="before")
    @classmethod
    def validate_gateway_console_media_dir(cls, value: Path | str | None) -> Path | None:
        """Validate optional staged raster media directory override at startup.

        Args:
            value: Raw directory path or None.
        Return:
            Expanded absolute Path or None.
        """
        result = validate_optional_absolute_dir(value=value, label="console_media_dir")
        return result

    @field_validator("runner_url")
    @classmethod
    def validate_runner_url(cls, value: str) -> str:
        """Normalize and validate the loopback Runner daemon origin.

        Args:
            value: Raw Runner origin from settings or environment.
        Return:
            Validated normalized loopback Runner origin.
        """
        result = validate_loopback_runner_url(value=value)
        return result

    @field_validator("alexandria_api_url")
    @classmethod
    def validate_alexandria_api_url(cls, value: str) -> str:
        """Normalize and validate the upstream Alexandria HTTP API origin.

        Args:
            value: Raw Alexandria origin from settings or environment.
        Return:
            Validated normalized Alexandria origin.
        """
        result = validate_alexandria_origin_url(value=value)
        return result

    @field_validator("redis_url")
    @classmethod
    def validate_gateway_redis_url(cls, value: str) -> str:
        """Validate the configured Redis TCP endpoint URL.

        Args:
            value: Raw Redis URL from settings or environment.
        Return:
            Stripped validated redis:// URL string.
        """
        result = validate_redis_endpoint_url(value=value)
        return result

    @field_validator("global_skill_roots")
    @classmethod
    def validate_gateway_global_skill_roots(cls, value: list[str]) -> list[str]:
        """Validate configured global user skill root paths.

        Args:
            value: Raw global skill root list from settings or environment.
        Return:
            Normalized non-empty global skill root strings.
        """
        result = validate_skill_roots(value=value, label="global_skill_roots")
        return result

    @field_validator("plugin_skill_roots")
    @classmethod
    def validate_gateway_plugin_skill_roots(cls, value: list[str]) -> list[str]:
        """Validate configured plugin skill root paths.

        Args:
            value: Raw plugin skill root list from settings or environment.
        Return:
            Normalized non-empty plugin skill root strings.
        """
        result = validate_skill_roots(value=value, label="plugin_skill_roots")
        return result

    @model_validator(mode="after")
    def validate_gateway_connection_pool(self) -> GatewayRuntimeSettings:
        """Verify pool bounds, daemon local_auth requirement, and media dir exclusion invariants.

        Args:
            None.
        Return:
            Validated GatewayRuntimeSettings instance.
        """
        if self.max_keepalive_connections > self.max_connections:
            raise ValueError("max_keepalive_connections cannot exceed max_connections")
        if self.schedule_daemon_execution_enabled and isinstance(
            self.local_auth, LocalAuthDisabled
        ):
            raise ValueError(
                "schedule_daemon_execution_enabled=True requires local_auth directory mode"
            )
        ensure_media_dir_not_excluded(
            console_media_dir=self.console_media_dir,
            excluded_roots=(self.excluded_build_root, self.rust_build_root),
        )
        result = self
        return result


class GatewayServerSettings(GatewayBaseSettings):
    """Standalone uvicorn bind address loaded from gateway_settings.env."""

    model_config = settings_model_config(
        env_prefix="GATEWAY_",
        module_name=SettingsModule.GATEWAY,
    )

    host: Annotated[
        str,
        Field(description="Bind host for standalone uvicorn execution."),
    ]
    port: Annotated[
        int,
        Field(description="Bind port for standalone uvicorn execution.", ge=1, le=65535),
    ]

    @field_validator("host")
    @classmethod
    def validate_gateway_server_host(cls, value: str) -> str:
        """Ensure the configured uvicorn bind host is non-empty.

        Args:
            value: Raw host value from settings or environment.
        Return:
            Stripped non-empty host string.
        """
        normalized = value.strip()
        if not normalized:
            raise ValueError("Gateway bind host must not be blank")
        return normalized


class GatewaySettings(StrictSchemaModel):
    """Composed immutable BFF configuration combining module settings."""

    forge: Annotated[
        ForgeSettings,
        Field(description="Forge backend configuration."),
    ]
    orchestration: Annotated[
        OrchestrationSettings,
        Field(description="Orchestration backend configuration."),
    ]
    runtime: Annotated[
        GatewayRuntimeSettings,
        Field(description="Gateway HTTP pool, diagnostics, and simulation policy."),
    ]
    database: Annotated[
        DatabaseSettings,
        Field(description="Gateway PostgreSQL persistence configuration."),
    ]

    @classmethod
    def from_env(cls) -> GatewaySettings:
        """Load each module settings class from its own module env source and process env.

        Args:
            None.
        Return:
            Validated GatewaySettings instance combining all module settings.
        """
        result = cls(
            forge=ForgeSettings(),
            orchestration=OrchestrationSettings(),
            runtime=GatewayRuntimeSettings(),
            database=DatabaseSettings(),
        )
        return result
