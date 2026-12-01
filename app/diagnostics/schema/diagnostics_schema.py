"""Strict Pydantic schemas for Gateway diagnostics endpoints."""

from typing import Annotated

from pydantic import Field

from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.request_trace_enums import ContractName
from app.shared.tracing.request_trace import TraceSnapshot
from app.shared.types.base_types import JsonObject, JsonValue


class ContractIssue(StrictSchemaModel):
    """Single Pydantic validation issue reported by contract diagnostics."""

    loc: Annotated[list[str], Field(description="Path to the invalid field.")]
    message: Annotated[str, Field(description="Validation failure description.")]
    type: Annotated[str, Field(description="Pydantic validation error type.")]


class ContractValidationResponse(StrictSchemaModel):
    """Response summarizing validation against one bound contract schema."""

    contract: Annotated[ContractName, Field(description="Public response contract validated.")]
    valid: Annotated[bool, Field(description="Whether the JSON payload matches the contract.")]
    errors: Annotated[list[ContractIssue], Field(description="Field-level validation errors.")]


class SchemaCatalogResponse(StrictSchemaModel):
    """Only contracts actually supplied by composition are advertised."""

    schemas: Annotated[JsonObject, Field(description="Registered JSON Schema contracts.")]


class ValidationPayload(StrictSchemaModel):
    """Untrusted JSON enclosed in an explicit diagnostics request contract."""

    value: Annotated[
        JsonValue, Field(description="Value to validate against the selected contract.")
    ]


class DaemonLogFileSnapshot(StrictSchemaModel):
    """Tail snapshot of one local Heterarchy daemon log file."""

    service: Annotated[
        str,
        Field(description="Daemon identifier: gateway, forge, orchestration, or runner."),
    ]
    log_path: Annotated[str, Field(description="Resolved filesystem path of the log file.")]
    available: Annotated[bool, Field(description="Whether the log file exists and is readable.")]
    size_bytes: Annotated[int, Field(description="Current log file size in bytes.", ge=0)]
    lines: Annotated[list[str], Field(description="Bounded tail lines from the daemon log file.")]


class DaemonLogsResponse(StrictSchemaModel):
    """Combined daemon log tails and recent BFF request traces for the Settings console."""

    log_directory: Annotated[str, Field(description="Configured local daemon log directory.")]
    services: Annotated[
        list[DaemonLogFileSnapshot],
        Field(description="Per-daemon log file tail snapshots."),
    ]
    recent_traces: Annotated[
        list[TraceSnapshot],
        Field(description="Most recent BFF request trace snapshots."),
    ]


class DiagnosticsErrorDetailResponse(StrictSchemaModel):
    """FastAPI HTTPException error detail shape for diagnostics endpoints."""

    detail: Annotated[str, Field(description="Sanitized diagnostics HTTP error detail.")]
