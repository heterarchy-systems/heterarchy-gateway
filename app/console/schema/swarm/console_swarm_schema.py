"""Strict request and response contracts for the Console Swarm launch preflight BFF."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.console.schema.types.console_swarm_types import WireConsoleSwarmSlotRole
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    NonBlankSwarmDriverText,
    fill_optional_wire_keys,
)
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    MAX_SWARM_RUN_MEMBERS,
    SwarmRunModeRequestSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_state_schema import (
    SwarmChannelSchema,
    SwarmMemberSchema,
    SwarmRunSchema,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64, UnsignedRevision
from app.orchestration.schema.types.orchestration_types import UInt32
from app.orchestration.schema.types.swarm_types import (
    NonNilCanonicalSwarmUUID,
    SwarmApprovalModeInput,
    SwarmCoordinatorProvider,
    SwarmDriverStatus,
    SwarmLaunchSlotProvider,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID

_DAG_TARGET_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("nodeId", None),
    ("declaredWriteManifestBlake3Hex", None),
)
_CONSOLE_SLOT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("rosterName", None),
    ("objective", None),
    ("allowSubagents", False),
    ("writeFiles", None),
)
_CONSOLE_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("registeredScope", None),
    ("authority", None),
    ("mode", None),
    ("dagTarget", None),
    ("stagedDagWaves", False),
    ("autonomousCoordinator", False),
    ("approvalMode", None),
    ("agentSlots", None),
    ("excludedModelIds", None),
    ("workspaceHostPath", None),
    ("startFromWaveIndex", None),
    ("priorWaveContext", None),
    ("reusedRosterNames", None),
)


class ConsoleRegisteredScopeInputSchema(StrictSchemaModel):
    """Client-observed Orchestration Workspace scope snapshot for staleness verification."""

    workspace_id: Annotated[
        WireUUID,
        Field(alias="workspaceId", description="Workspace UUID."),
    ]
    revision: Annotated[
        UnsignedRevision,
        Field(description="Observed Orchestration scope mutation revision."),
    ]
    location_id: Annotated[
        WireUUID,
        Field(alias="locationId", description="Parent Forge Location UUID."),
    ]
    location_revision: Annotated[
        PositiveInt64,
        Field(alias="locationRevision", ge=1, description="Observed Forge Location revision."),
    ]
    workspace_revision: Annotated[
        PositiveInt64,
        Field(alias="workspaceRevision", ge=1, description="Observed Forge Workspace revision."),
    ]
    locator: Annotated[
        str,
        Field(description="Canonical Forge workspace locator string."),
    ]
    active: Annotated[
        bool,
        Field(description="Whether the client observed this registered scope as active."),
    ]


class ConsoleSwarmAuthoritySchema(StrictSchemaModel):
    """Explicit Forge Writer Lease and Workspace participant proof for Swarm launch."""

    writer_lease_id: Annotated[
        NonNilCanonicalSwarmUUID,
        Field(alias="writerLeaseId", description="Active Forge Writer Lease UUID."),
    ]
    expected_lease_revision: Annotated[
        int,
        Field(
            alias="expectedLeaseRevision",
            ge=1,
            description="Expected positive Forge Writer Lease revision.",
        ),
    ]
    participant_id: Annotated[
        NonNilCanonicalSwarmUUID,
        Field(alias="participantId", description="Canonical non-nil Workspace participant UUID."),
    ]


class ConsoleDagTargetSchema(StrictSchemaModel):
    """Client-selected Forge DAG target resolved fail-closed on the server before launch."""

    goal_id: Annotated[
        str,
        Field(alias="goalId", description="Target Forge Goal UUID string."),
    ]
    node_id: Annotated[
        str | None,
        Field(alias="nodeId", description="Optional target active DAG node UUID string."),
    ]
    declared_write_manifest_blake3_hex: Annotated[
        str | None,
        Field(
            alias="declaredWriteManifestBlake3Hex",
            description="Required non-zero 64-hex BLAKE3 digest of declared write paths.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted optional DAG target keys.

        Args:
            value: Unvalidated DAG target JSON payload.
        Return:
            Normalized DAG target payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_DAG_TARGET_OPTIONAL_KEYS)
        return result


class ConsoleLaunchAgentSlotSchema(StrictSchemaModel):
    """Explicit composer roster slot forwarded to Orchestration without model fallback."""

    role: Annotated[
        WireConsoleSwarmSlotRole,
        Field(description="Composer slot role (COORDINATOR, WORKER, VERIFIER, LEADER_CANDIDATE)."),
    ]
    roster_name: Annotated[
        str | None,
        Field(alias="rosterName", description="Optional human-readable roster name."),
    ]
    provider: Annotated[
        SwarmLaunchSlotProvider,
        Field(description="Target CLI provider (codex, agy, claude, or auto)."),
    ]
    model_id: Annotated[
        NonBlankSwarmDriverText,
        Field(alias="modelId", min_length=1, description="Nonblank target model identifier."),
    ]
    effect: Annotated[
        NonBlankSwarmDriverText,
        Field(min_length=1, description="Nonblank reasoning effort level."),
    ]
    objective: Annotated[
        str | None,
        Field(description="Optional role-specific objective override."),
    ]
    allow_subagents: Annotated[
        bool,
        Field(
            alias="allowSubagents",
            description="Whether this slot may spawn bounded subagents.",
        ),
    ]
    write_files: Annotated[
        list[str] | None,
        Field(
            alias="writeFiles",
            description="Optional declared write file paths validated by Orchestration.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional slot keys.

        Args:
            value: Unvalidated console agent slot JSON payload.
        Return:
            Normalized agent slot payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONSOLE_SLOT_OPTIONAL_KEYS)
        return result


class ConsoleLaunchSwarmRequest(StrictSchemaModel):
    """Single-call Console BFF request performing scope, lease, DAG, and CLI preflight."""

    request_id: Annotated[
        NonNilCanonicalSwarmUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    prompt: Annotated[
        NonBlankSwarmDriverText,
        Field(min_length=1, description="Nonblank Swarm objective prompt."),
    ]
    scope: Annotated[
        ForgeWorkspaceScope,
        Field(description="Revision-pinned Forge Workspace scope."),
    ]
    count: Annotated[
        UInt32,
        Field(
            ge=1,
            le=MAX_SWARM_RUN_MEMBERS,
            description="Requested roster size (1..=12).",
        ),
    ]
    provider: Annotated[
        SwarmCoordinatorProvider,
        Field(description="Coordinator CLI provider (codex, agy, or claude)."),
    ]
    model_id: Annotated[
        NonBlankSwarmDriverText,
        Field(alias="modelId", min_length=1, description="Nonblank coordinator model identifier."),
    ]
    effect: Annotated[
        NonBlankSwarmDriverText,
        Field(min_length=1, description="Nonblank coordinator reasoning effort."),
    ]
    title: Annotated[
        str | None,
        Field(description="Optional explicit Swarm run title; omit so Orchestration derives it."),
    ]
    registered_scope: Annotated[
        ConsoleRegisteredScopeInputSchema | None,
        Field(
            alias="registeredScope",
            description="Optional client-observed Orchestration Workspace scope snapshot.",
        ),
    ]
    authority: Annotated[
        ConsoleSwarmAuthoritySchema | None,
        Field(description="Optional explicit Forge Writer Lease and participant proof."),
    ]
    mode: Annotated[
        SwarmRunModeRequestSchema | None,
        Field(description="Optional explicit Swarm run mode when dagTarget is omitted."),
    ]
    dag_target: Annotated[
        ConsoleDagTargetSchema | None,
        Field(alias="dagTarget", description="Optional Forge DAG target resolved fail-closed."),
    ]
    staged_dag_waves: Annotated[
        bool,
        Field(alias="stagedDagWaves", description="Whether to execute in staged DAG waves."),
    ]
    autonomous_coordinator: Annotated[
        bool,
        Field(
            alias="autonomousCoordinator",
            description="Whether the coordinator autonomously delegates and builds the roster.",
        ),
    ]
    approval_mode: Annotated[
        SwarmApprovalModeInput | None,
        Field(alias="approvalMode", description="Optional composer or wire CLI approval mode."),
    ]
    agent_slots: Annotated[
        list[ConsoleLaunchAgentSlotSchema] | None,
        Field(
            alias="agentSlots",
            max_length=MAX_SWARM_RUN_MEMBERS,
            description="Optional explicit composer roster slots.",
        ),
    ]
    excluded_model_ids: Annotated[
        list[str] | None,
        Field(
            alias="excludedModelIds",
            description="Optional excluded model or family identifiers forwarded to Orchestration.",
        ),
    ]
    workspace_host_path: Annotated[
        str | None,
        Field(alias="workspaceHostPath", description="Optional local host worktree path."),
    ]
    start_from_wave_index: Annotated[
        UInt32 | None,
        Field(alias="startFromWaveIndex", description="Optional starting staged DAG wave index."),
    ]
    prior_wave_context: Annotated[
        str | None,
        Field(
            alias="priorWaveContext",
            description="Optional serialized context carried from earlier waves.",
        ),
    ]
    reused_roster_names: Annotated[
        list[str] | None,
        Field(
            alias="reusedRosterNames",
            description="Optional roster names reused from earlier wave outputs.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional Console launch keys.

        Args:
            value: Unvalidated Console Swarm launch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONSOLE_LAUNCH_OPTIONAL_KEYS)
        return result


class ConsoleLaunchSwarmResponse(StrictSchemaModel):
    """Console BFF launch result combining Orchestration launch output and verified scope."""

    run: Annotated[SwarmRunSchema, Field(description="Canonical launched Swarm run readback.")]
    main_channel: Annotated[
        SwarmChannelSchema,
        Field(alias="mainChannel", description="Default main channel readback."),
    ]
    members: Annotated[
        list[SwarmMemberSchema],
        Field(description="Initial Swarm roster admitted for the run."),
    ]
    driver_status: Annotated[
        SwarmDriverStatus,
        Field(alias="driverStatus", description="Live autonomous driver status."),
    ]
    replayed: Annotated[
        bool,
        Field(description="Whether Orchestration replayed a prior launch request."),
    ]
    registered_scope: Annotated[
        WorkspaceQueryScopeSchema,
        Field(
            alias="registeredScope",
            description="Verified active Workspace query scope registered in Orchestration.",
        ),
    ]
