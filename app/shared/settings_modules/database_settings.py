"""Immutable PostgreSQL database configuration read from database_settings.env."""

import re
from typing import Annotated

from pydantic import Field, field_validator
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.shared.ingredient_element.gateway.settings_module_enums import SettingsModule
from app.shared.settings_modules.base_settings import (
    GatewayBaseSettings,
    settings_model_config,
)

_REQUIRED_DB_SCHEME = "postgresql+asyncpg://"
_PG_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}\Z")


def _normalize_database_url(*, raw: str) -> str:
    """Validate an async PostgreSQL SQLAlchemy database URL for Gateway persistence.

    Args:
        raw: Raw configured database URL string.
    Return:
        Normalized non-empty URL using the postgresql+asyncpg driver.
    """
    normalized = raw.strip()
    if not normalized or "\x00" in normalized or "\n" in normalized or "\r" in normalized:
        raise ValueError("Gateway database URL must be a non-empty single-line string")
    if not normalized.startswith(_REQUIRED_DB_SCHEME):
        raise ValueError("Gateway database URL must use the postgresql+asyncpg:// driver")
    try:
        parsed = make_url(normalized)
    except ArgumentError as error:
        raise ValueError(f"Gateway database URL is invalid: {error}") from error
    if not parsed.host or not parsed.database:
        raise ValueError("PostgreSQL database URL must include a host and database name")
    if "search_path" in parsed.query:
        raw_search_path = parsed.query["search_path"]
        if not isinstance(raw_search_path, str) or not _PG_IDENTIFIER_PATTERN.fullmatch(
            raw_search_path
        ):
            raise ValueError("PostgreSQL search_path must be a single valid identifier")
    result = normalized
    return result


class DatabaseSettings(GatewayBaseSettings):
    """Gateway PostgreSQL persistence settings with explicit required fields."""

    model_config = settings_model_config(
        env_prefix="GATEWAY_",
        module_name=SettingsModule.DATABASE,
    )

    database_url: Annotated[
        str,
        Field(description="Async SQLAlchemy database URL for Gateway persistence."),
    ]
    database_pool_size: Annotated[
        int,
        Field(
            description="PostgreSQL connection pool size for Gateway persistence.",
            ge=1,
            le=100,
        ),
    ]
    database_max_overflow: Annotated[
        int,
        Field(
            description="Maximum overflow connections for Gateway PostgreSQL pool.",
            ge=0,
            le=100,
        ),
    ]
    database_pool_timeout_seconds: Annotated[
        float,
        Field(
            description="Connection pool checkout timeout in seconds.",
            gt=0.0,
            le=60.0,
        ),
    ]
    database_echo: Annotated[
        bool,
        Field(description="Emit SQLAlchemy SQL statements when enabled."),
    ]

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        """Normalize and validate the async SQLAlchemy database URL.

        Args:
            value: Raw database URL from settings or environment.
        Return:
            Validated database URL string.
        """
        result = _normalize_database_url(raw=value)
        return result
