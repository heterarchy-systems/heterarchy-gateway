"""Typed Gateway probe responses."""

from typing import Annotated, Literal

from pydantic import Field

from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    HealthCheckStatusEnum,
)


class HealthLiveResponse(StrictSchemaModel):
    """Gateway process liveness."""

    status: Annotated[Literal["ok"], Field(description="The Gateway process is available.")]


class HealthReadyResponse(StrictSchemaModel):
    """Gateway readiness for requests that depend on Console storage."""

    status: Annotated[
        Literal["ready", "not_ready"],
        Field(description="Whether the Gateway can reach its database."),
    ]


class HealthChecks(StrictSchemaModel):
    """Gateway-owned dependency health."""

    database: Annotated[
        Literal["ok", "unavailable"],
        Field(description="Result of an actual database connectivity check."),
    ]
    redis: Annotated[
        HealthCheckStatusEnum,
        Field(description="Result of an actual Redis PING check (or disabled in isolated mode)."),
    ]
    local_auth: Annotated[
        HealthCheckStatusEnum,
        Field(description="Local auth token-file readiness when local_auth directory is active."),
    ]


class HealthHeartbeatResponse(HealthReadyResponse):
    """Readiness and diagnostic detail for Gateway-owned dependencies."""

    checks: Annotated[HealthChecks, Field(description="Gateway dependency check results.")]
