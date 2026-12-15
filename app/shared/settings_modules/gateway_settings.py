"""Immutable gateway runtime, server, and composed settings modules."""

import ipaddress
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import AliasChoices, Field, field_validator, model_validator

from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.settings_module_enums import SettingsModule
from app.shared.settings_modules.base_settings import (
    GatewayBaseSettings,
    settings_model_config,
    validate_backend_origin,
)
from app.shared.settings_modules.database_settings import DatabaseSettings
from app.shared.settings_modules.forge_settings import ForgeSettings
from app.shared.settings_modules.orchestration_settings import OrchestrationSettings

_MAX_SKILL_ROOTS = 16
_MAX_SKILL_ROOT_CHARS = 4096
DEFAULT_GLOBAL_SKILL_ROOTS: tuple[str, ...] = (
    "~/.agents/skills",
    "~/.gemini/config/skills",
    "~/.codex/skills",
    "~/.claude/skills",
)
DEFAULT_PLUGIN_SKILL_ROOTS: tuple[str, ...] = ("~/.gemini/config/plugins/*/skills",)


def _is_loopback_host(*, host: str | None) -> bool:
    """Determine whether one parsed URL host targets the local loopback interface.

    Args:
        host: Extracted URL host string or None.
    Return:
        True when host is localhost or a loopback IP address.
    """
    if host is None:
        result = False
        return result
    if host.lower() == "localhost":
        result = True
        return result
    try:
        result = ipaddress.ip_address(host).is_loopback
    except ValueError:
        result = False
    return result


def _validate_skill_roots(*, value: list[str], label: str) -> list[str]:
    """Validate bounded non-empty local skill root paths.

    Args:
        value: Configured skill root paths.
        label: Field label used in validation errors.
    Return:
        Normalized skill root paths stripped of surrounding whitespace.
    """
    if len(value) > _MAX_SKILL_ROOTS:
        raise ValueError(f"{label} cannot contain more than {_MAX_SKILL_ROOTS} roots")
    normalized: list[str] = []
    for raw_root in value:
        cleaned = raw_root.strip()
        if not cleaned or len(cleaned) > _MAX_SKILL_ROOT_CHARS or "\x00" in cleaned:
            raise ValueError(f"{label} entries must be non-empty bounded paths without NUL bytes")
        normalized.append(cleaned)
    return normalized


def _validate_optional_absolute_dir(*, value: Path | str | None, label: str) -> Path | None:
    """Validate an optional bounded absolute directory path without NUL bytes.

    Args:
        value: Raw directory path from settings or None.
        label: Field label used in validation errors.
    Return:
        Expanded absolute Path when configured, or None when disabled.
    """
    if value is None:
        return None
    raw = str(value).strip()
    expanded = (
        Path(raw).expanduser()
        if raw and len(raw) <= _MAX_SKILL_ROOT_CHARS and "\x00" not in raw
        else None
    )
    if expanded is None or not expanded.is_absolute():
        raise ValueError(f"{label} must be a non-empty bounded absolute path without NUL bytes")
    return expanded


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
    ] = True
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
    local_auth_fallback_dir: Annotated[
        Path | None,
        Field(
            description="Optional local loopback bearer-token directory (disabled when None).",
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
    ] = "http://127.0.0.1:8800"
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
    ] = "http://127.0.0.1:8000"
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
    ] = "redis://127.0.0.1:6379/0"

    @field_validator("local_auth_fallback_dir", mode="before")
    @classmethod
    def validate_gateway_local_auth_fallback_dir(
        cls,
        value: Path | str | None,
    ) -> Path | None:
        """Validate and normalize the optional local loopback bearer-token directory.

        Args:
            value: Raw directory path from gateway_settings.env or None.
        Return:
            Expanded absolute Path when configured, or None when disabled.
        """
        result = _validate_optional_absolute_dir(
            value=value,
            label="local_auth_fallback_dir",
        )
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
        result = validate_backend_origin(value=value)
        parsed = httpx.URL(result)
        if parsed.raw_path != b"/":
            raise ValueError("Runner URL must be an origin without an API path")
        if not _is_loopback_host(host=parsed.host):
            raise ValueError("Runner URL must target a loopback host")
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
        result = validate_backend_origin(value=value)
        if httpx.URL(result).raw_path != b"/":
            raise ValueError("Alexandria API URL must be an origin without an API path")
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
        normalized = value.strip()
        if not normalized.startswith("redis://") or "\x00" in normalized:
            raise ValueError("Gateway redis_url must start with redis://")
        parsed = httpx.URL(normalized)
        if not parsed.host:
            raise ValueError("Gateway redis_url must include a host")
        return normalized

    @field_validator("global_skill_roots")
    @classmethod
    def validate_gateway_global_skill_roots(cls, value: list[str]) -> list[str]:
        """Validate configured global user skill root paths.

        Args:
            value: Raw global skill root list from settings or environment.
        Return:
            Normalized non-empty global skill root strings.
        """
        result = _validate_skill_roots(value=value, label="global_skill_roots")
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
        result = _validate_skill_roots(value=value, label="plugin_skill_roots")
        return result

    @model_validator(mode="after")
    def validate_gateway_connection_pool(self) -> GatewayRuntimeSettings:
        """Verify that keepalive connections never exceed total pooled connections.

        Args:
            None.
        Return:
            Validated GatewayRuntimeSettings instance.
        """
        if self.max_keepalive_connections > self.max_connections:
            raise ValueError("max_keepalive_connections cannot exceed max_connections")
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
