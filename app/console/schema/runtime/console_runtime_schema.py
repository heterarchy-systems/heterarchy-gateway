"""Pydantic contracts for unified Console runtime domain and build-root settings."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel


class ConsoleRuntimeSettingsResponse(StrictSchemaModel):
    """Current persisted and effective runtime domain, MCP, and build-root settings."""

    public_domain: Annotated[
        str | None,
        Field(description="User-registered HTTPS public domain origin, or null when unset."),
    ]
    effective_gateway_origin: Annotated[
        str,
        Field(description="Externally visible Gateway origin resolved from the incoming request."),
    ]
    effective_mcp_origin: Annotated[
        str,
        Field(description="Effective origin advertised by OAuth 2.0 and remote MCP endpoints."),
    ]
    mcp_domain_registered: Annotated[
        bool,
        Field(description="Whether an explicit HTTPS public domain is registered or configured."),
    ]
    excluded_build_root: Annotated[
        str | None,
        Field(description="User-registered excluded build root path, or null when unset."),
    ]
    effective_excluded_build_roots: Annotated[
        list[str],
        Field(description="Ordered active excluded build root directories currently enforced."),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Last runtime settings update timestamp in Unix milliseconds.", ge=0),
    ]


class UpdateConsoleRuntimeSettingsRequest(ConsoleInputModel):
    """Update or clear Console runtime public domain and excluded build root settings."""

    public_domain: Annotated[
        str | None,
        Field(
            description="HTTPS public domain origin (e.g. mcp.example.com), or empty/null to clear.",
            max_length=512,
        ),
    ]
    excluded_build_root: Annotated[
        str | None,
        Field(
            description="Clean absolute POSIX excluded build root path, or empty/null to clear.",
            max_length=4096,
        ),
    ]


class ConsoleTurnLimitsResponse(StrictSchemaModel):
    """Turn limits in force, with the default and bounds Orchestration applies."""

    verdict_turn_minutes: Annotated[
        int,
        Field(
            alias="verdictTurnMinutes",
            description="Minutes allowed for a turn that must end in a verdict.",
        ),
    ]
    default_verdict_turn_minutes: Annotated[
        int,
        Field(
            alias="defaultVerdictTurnMinutes",
            description="Minutes that apply until the operator saves a limit.",
        ),
    ]
    min_minutes: Annotated[
        int,
        Field(alias="minMinutes", description="Smallest limit Orchestration accepts."),
    ]
    max_minutes: Annotated[
        int,
        Field(alias="maxMinutes", description="Largest limit Orchestration accepts."),
    ]


class UpdateConsoleTurnLimitsRequest(StrictSchemaModel):
    """Change the turn limits; Orchestration checks the bounds."""

    verdict_turn_minutes: Annotated[
        int,
        Field(
            alias="verdictTurnMinutes",
            description="Minutes allowed for a turn that must end in a verdict.",
        ),
    ]
