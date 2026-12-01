"""Strict schemas for durable Console project scope provisioning intent records and diagnostics."""

from enum import StrEnum
from functools import partial
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, field_validator

from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.types.wire_scalar_types import (
    parse_wire_enum,
    reject_control_chars,
    require_non_blank_str,
)

SCOPE_INTENT_SCHEMA_VERSION: Literal[1] = 1
SCOPE_INTENTS_MAX_PAGE_LIMIT = 100
SCOPE_INTENTS_DEFAULT_PAGE_LIMIT = 50
SCOPE_INTENTS_MAX_OFFSET = 10_000


class ScopeProvisionIntentStatusEnum(StrEnum):
    """Durable lifecycle states for a Console project scope provisioning attempt."""

    IN_FLIGHT = "IN_FLIGHT"
    CONFIRMED = "CONFIRMED"
    UNCERTAIN = "UNCERTAIN"


class ScopeProvisionStageEnum(StrEnum):
    """Execution phase recorded in a durable scope provisioning intent record."""

    PRE_FORGE = "pre_forge"
    FORGE_LOCATION = "forge_location"
    FORGE_WORKSPACE = "forge_workspace"
    ORCHESTRATION_REGISTER = "orchestration_register"
    ORCHESTRATION_VERIFY = "orchestration_verify"
    CONFIRMED = "confirmed"


class ScopeIntentUncertainReasonEnum(StrEnum):
    """Sanitized closed reason codes explaining why a provisioning attempt ended UNCERTAIN."""

    FORGE_UNCONFIRMED = "forge_unconfirmed"
    FORGE_READBACK_MISMATCH = "forge_readback_mismatch"
    FORGE_TIMEOUT = "forge_timeout"
    FORGE_TRANSPORT_ERROR = "forge_transport_error"
    FORGE_UPSTREAM_ERROR = "forge_upstream_error"
    ORCHESTRATION_TIMEOUT = "orchestration_timeout"
    ORCHESTRATION_TRANSPORT_ERROR = "orchestration_transport_error"
    ORCHESTRATION_UPSTREAM_ERROR = "orchestration_upstream_error"
    ORCHESTRATION_READBACK_MISSING = "orchestration_readback_missing"
    ORCHESTRATION_READBACK_MISMATCH = "orchestration_readback_mismatch"
    ORCHESTRATION_REPLAY_UNCONFIRMED = "orchestration_replay_unconfirmed"
    PROJECT_DELETED_DURING_PROVISIONING = "project_deleted_during_provisioning"
    WORKSPACE_TOMBSTONED = "workspace_tombstoned"
    DELAYED_COMMIT_AFTER_DELETE = "delayed_commit_after_delete"
    HOST_PATH_CHANGED = "host_path_changed"
    REQUEST_CANCELLED = "request_cancelled"
    UNEXPECTED_ERROR = "unexpected_error"


type WireScopeProvisionIntentStatus = Annotated[
    ScopeProvisionIntentStatusEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeProvisionIntentStatusEnum)),
]
type WireScopeProvisionStage = Annotated[
    ScopeProvisionStageEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeProvisionStageEnum)),
]
type WireScopeIntentUncertainReason = Annotated[
    ScopeIntentUncertainReasonEnum,
    BeforeValidator(partial(parse_wire_enum, ScopeIntentUncertainReasonEnum)),
]


class ScopeProvisionIntentRecord(StrictSchemaModel):
    """Durable versioned intent record persisted under HubMetaORM key scope_intent:{project_id}:{attempt_id}."""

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
            description="Deterministic UUID5 request_id sent to Orchestration register_scope.",
            max_length=64,
        ),
    ]
    expected_scope_revision: Annotated[
        int | None,
        Field(
            description="Expected Orchestration scope revision submitted with register_scope.", ge=0
        ),
    ]
    scope_revision: Annotated[
        int | None,
        Field(description="Observed Orchestration scope revision.", ge=1),
    ]
    generation: Annotated[
        int | None,
        Field(description="Observed Orchestration scope generation.", ge=1),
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


class ScopeWorkspaceAliasRecord(StrictSchemaModel):
    """Durable mapping between a Console project_id and an adopted distinct Forge workspace_id."""

    schema_version: Annotated[
        Literal[1],
        Field(description="Explicit alias schema version."),
    ]
    project_id: Annotated[
        str,
        Field(description="Canonical Console project identifier.", min_length=1, max_length=128),
    ]
    workspace_id: Annotated[
        str,
        Field(
            description="Adopted Forge Workspace UUID differing from project_id.",
            min_length=1,
            max_length=128,
        ),
    ]
    updated_at_ms: Annotated[
        int,
        Field(description="Epoch milliseconds when this alias was recorded.", ge=0),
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
        Field(description="Deterministic Orchestration register request_id, if prepared."),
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
