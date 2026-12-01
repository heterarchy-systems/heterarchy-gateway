"""Typed Gateway probe responses."""

from typing import Annotated, Literal

from pydantic import Field

from app.shared.base_schema import StrictSchemaModel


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


class HealthHeartbeatResponse(HealthReadyResponse):
    """Readiness and diagnostic detail for Gateway-owned dependencies."""

    checks: Annotated[HealthChecks, Field(description="Gateway dependency check results.")]
