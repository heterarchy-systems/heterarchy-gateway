"""Strict schemas for durable Console project scope provisioning intent records and diagnostics."""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.console.schema.types.console_project_scope_intent_types import (
    WireScopeIntentUncertainReason,
    WireScopeProvisionIntentStatus,
    WireScopeProvisionStage,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_hub_enums import ScopeProvisionIntentStatusEnum
from app.shared.types.wire_scalar_types import (
    reject_control_chars,
    require_non_blank_str,
)

SCOPE_INTENT_SCHEMA_VERSION: Literal[1] = 1
SCOPE_INTENTS_MAX_PAGE_LIMIT = 100
SCOPE_INTENTS_DEFAULT_PAGE_LIMIT = 50
SCOPE_INTENTS_MAX_OFFSET = 10_000


class ScopeProvisionIntentRecord(StrictSchemaModel):
    """Durable versioned intent record persisted in the indexed console_scope_intents table."""

    schema_version: Annotated[
        Literal[1],
        Field(description="Explicit record schema version for forward-safe fail-closed reads."),
    ]
    project_id: Annotated[
        str,
        Field(description="Canonical Console project identifier.", min_length=1, max_length=128),
    ]
    attempt_id: Annotated[
        str,
        Field(
            description="Unique attempt identifier for this provisioning run.",
            min_length=1,
            max_length=64,
        ),
    ]
    status: Annotated[
        WireScopeProvisionIntentStatus,
        Field(description="Durable attempt state: IN_FLIGHT, CONFIRMED, or UNCERTAIN."),
    ]
    stage: Annotated[
        WireScopeProvisionStage,
        Field(description="Last recorded provisioning execution stage."),
    ]
    host_path: Annotated[
        str,
        Field(
            description="Persisted project host path observed at attempt start.",
            min_length=1,
            max_length=1024,
        ),
    ]
    input_digest: Annotated[
        str,
        Field(
            description="SHA-256 hex digest of normalized provisioning inputs.",
            min_length=1,
            max_length=128,
        ),
    ]
    location_id: Annotated[
        str | None,
        Field(description="Resolved or attempted Forge Location UUID.", max_length=64),
    ]
    location_revision: Annotated[
        int | None,
        Field(description="Observed Forge Location revision.", ge=1),
    ]
    workspace_id: Annotated[
        str | None,
        Field(description="Proposed or adopted Forge Workspace UUID.", max_length=128),
    ]
    workspace_revision: Annotated[
        int | None,
        Field(description="Observed Forge Workspace revision.", ge=1),
    ]
    locator: Annotated[
        str | None,
        Field(description="Canonical Forge hf1 workspace locator.", max_length=4096),
    ]
    orchestration_request_id: Annotated[
        str | None,
        Field(
            description="Request id of the former Orchestration scope step; null on new rows.",
            max_length=64,
        ),
    ]
    expected_scope_revision: Annotated[
        int | None,
        Field(
            description="Revision sent by the former Orchestration step; null on new rows.", ge=0
        ),
    ]
    scope_revision: Annotated[
        int | None,
        Field(description="Former Orchestration scope revision; null on new rows.", ge=1),
    ]
    generation: Annotated[
        int | None,
        Field(description="Former Orchestration scope generation; null on new rows.", ge=1),
    ]
    delete_requested: Annotated[
        bool,
        Field(
            description="True when a local project delete requested cancellation/tombstone of this intent."
        ),
    ]
    uncertain_reason: Annotated[
        WireScopeIntentUncertainReason | None,
        Field(description="Closed reason code when status is UNCERTAIN, else null."),
    ]
    created_at_ms: Annotated[
        int,
        Field(description="Epoch milliseconds when this intent was first persisted.", ge=0),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Epoch milliseconds of the last durable update.", ge=0),
    ]


class ScopeProvisionIntentItem(StrictSchemaModel):
    """Operator-visible diagnostic view of one durable scope provisioning intent record."""

    project_id: Annotated[
        str,
        Field(description="Console project identifier (retained even after project deletion)."),
    ]
    attempt_id: Annotated[
        str,
        Field(description="Provisioning attempt identifier."),
    ]
    status: Annotated[
        WireScopeProvisionIntentStatus,
        Field(description="Durable attempt state: IN_FLIGHT, CONFIRMED, or UNCERTAIN."),
    ]
    stage: Annotated[
        WireScopeProvisionStage,
        Field(description="Execution stage recorded for this attempt."),
    ]
    project_exists: Annotated[
        bool,
        Field(description="Whether the Console project row still exists locally."),
    ]
    workspace_id: Annotated[
        str | None,
        Field(description="Resolved or adopted Forge Workspace UUID, if known."),
    ]
    location_id: Annotated[
        str | None,
        Field(description="Resolved Forge Location UUID, if known."),
    ]
    orchestration_request_id: Annotated[
        str | None,
        Field(description="Request id of the former Orchestration scope step, if any."),
    ]
    delete_requested: Annotated[
        bool,
        Field(description="Whether local deletion marked this intent with delete intent."),
    ]
    uncertain_reason: Annotated[
        WireScopeIntentUncertainReason | None,
        Field(description="Closed reason code when status is UNCERTAIN, else null."),
    ]
    created_at_ms: Annotated[
        int,
        Field(description="Creation timestamp in epoch milliseconds.", ge=0),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Last update timestamp in epoch milliseconds.", ge=0),
    ]


class ScopeProvisionIntentsResponse(StrictSchemaModel):
    """Paginated operator diagnostic response listing durable scope provisioning intent records."""

    items: Annotated[
        list[ScopeProvisionIntentItem],
        Field(description="Bounded page of durable scope provisioning intent records."),
    ]
    total_count: Annotated[
        int,
        Field(
            description="Total matching valid intent records across existing and deleted projects.",
            ge=0,
        ),
    ]
    limit: Annotated[
        int,
        Field(description="Applied page size cap.", ge=1, le=SCOPE_INTENTS_MAX_PAGE_LIMIT),
    ]
    offset: Annotated[
        int,
        Field(description="Applied zero-based offset.", ge=0, le=SCOPE_INTENTS_MAX_OFFSET),
    ]
    has_more: Annotated[
        bool,
        Field(description="Whether additional matching intent records exist beyond this page."),
    ]
    corrupted_count: Annotated[
        int,
        Field(
            description="Count of unreadable or unknown-version intent rows blocking remote mutations.",
            ge=0,
        ),
    ]


class ScopeProvisionIntentsFilter(BaseFilter):
    """Bounded query filter for authenticated operator inspection of durable scope intents."""

    project_id: Annotated[
        str | None,
        Field(
            description="Optional Console project identifier (includes deleted projects).",
            min_length=1,
            max_length=128,
        ),
    ] = None
    status: Annotated[
        ScopeProvisionIntentStatusEnum | None,
        Field(
            description="Optional durable intent status filter (IN_FLIGHT, CONFIRMED, UNCERTAIN)."
        ),
    ] = None
    limit: Annotated[
        int,
        Field(
            description="Maximum records returned in one page.",
            ge=1,
            le=SCOPE_INTENTS_MAX_PAGE_LIMIT,
        ),
    ] = SCOPE_INTENTS_DEFAULT_PAGE_LIMIT
    offset: Annotated[
        int,
        Field(
            description="Zero-based pagination offset.",
            ge=0,
            le=SCOPE_INTENTS_MAX_OFFSET,
        ),
    ] = 0

    @field_validator("project_id")
    @classmethod
    def validate_project_id(cls, value: str | None) -> str | None:
        """Trim and validate optional project_id query filter without control characters.

        Args:
            value: Optional raw project_id query parameter.
        Return:
            Sanitized project_id string or None when omitted.
        """
        if value is None:
            return None
        cleaned = reject_control_chars(
            value=require_non_blank_str(value=value.strip(), label="project_id"),
            allow_newlines=False,
            label="project_id",
        )
        return cleaned
