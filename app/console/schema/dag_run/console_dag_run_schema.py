"""Strict request and response contracts for the Console DAG-run launch preflight BFF."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.dag_run.console_dag_context_pack_schema import (
    ConsoleLaunchContextPackOptionsSchema,
    TurnContextPackSchema,
)
from app.console.schema.types.console_dag_run_types import WireConsoleDagRunSlotRole
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    DagRunAcceptanceCriterionInputSchema,
    require_team_for_organization,
    require_unique_acceptance_criterion_ids,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
    require_unique_mcp_server_ids,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    MAX_DAG_RUN_MEMBERS,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunMemberSchema,
    DagRunSchema,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64, UnsignedRevision
from app.orchestration.schema.types.dag_run_types import (
    DagRunApprovalModeInput,
    DagRunCoordinatorProvider,
    DagRunDriverStatus,
    DagRunExecutionPlanKind,
    DagRunLaunchSlotProvider,
    DagRunStaffingPolicyKind,
    DagRunTaskLane,
    DagSettlementMode,
    NonBlankDagRunDriverText,
    NonNilCanonicalDagRunUUID,
    SeatCriticality,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
    MAX_DAG_RUN_MCP_SERVERS,
)
from app.shared.types.wire_scalar_types import (
    OptionalPersonaSkillIdInput,
    WireUUID,
    fill_optional_wire_keys,
)

_DAG_TARGET_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("nodeId", None),
    ("declaredWriteManifestBlake3Hex", None),
)
_CONSOLE_SLOT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("rosterName", None),
    ("objective", None),
    ("personaSkillId", None),
    ("allowSubagents", False),
    ("writeFiles", None),
    ("seatCriticality", None),
)
_CONSOLE_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("registeredScope", None),
    ("authority", None),
    ("dagTarget", None),
    ("stagedDagWaves", False),
    ("autonomousCoordinator", False),
    ("executionPlan", None),
    ("staffingPolicy", None),
    ("approvalMode", None),
    ("agentSlots", None),
    ("excludedModelIds", None),
    ("workspaceHostPath", None),
    ("startFromWaveIndex", None),
    ("priorWaveContext", None),
    ("reusedRosterNames", None),
    ("teamId", None),
    ("organizationId", None),
    ("acceptanceCriteria", None),
    ("captureBaseline", None),
    ("taskLane", None),
    ("includeTurnContextPack", False),
    ("turnContextPackOptions", None),
    ("mcpServers", None),
    ("settlementMode", None),
    ("ceoFullDelegation", None),
    ("allowDegradedCeoSettlement", None),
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


class ConsoleDagRunAuthoritySchema(StrictSchemaModel):
    """Explicit Forge Writer Lease and Workspace participant proof for DAG-run launch."""

    writer_lease_id: Annotated[
        NonNilCanonicalDagRunUUID,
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
        NonNilCanonicalDagRunUUID,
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
        WireConsoleDagRunSlotRole,
        Field(
            description=(
                "Composer slot role (COORDINATOR, RESEARCHER, WORKER, REVIEWER, VERIFIER, "
                "SYNTHESIZER, LEADER_CANDIDATE)."
            ),
        ),
    ]
    roster_name: Annotated[
        str | None,
        Field(alias="rosterName", description="Optional human-readable roster name."),
    ]
    provider: Annotated[
        DagRunLaunchSlotProvider,
        Field(description="Target CLI provider (codex, agy, claude, or auto)."),
    ]
    model_id: Annotated[
        NonBlankDagRunDriverText,
        Field(alias="modelId", min_length=1, description="Nonblank target model identifier."),
    ]
    effect: Annotated[
        NonBlankDagRunDriverText,
        Field(min_length=1, description="Nonblank reasoning effort level."),
    ]
    objective: Annotated[
        str | None,
        Field(description="Optional role-specific objective override."),
    ]
    persona_skill_id: Annotated[
        OptionalPersonaSkillIdInput,
        Field(
            alias="personaSkillId",
            description="Optional bound Mission Persona skill ID override for this slot.",
        ),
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
    seat_criticality: Annotated[
        SeatCriticality | None,
        Field(
            alias="seatCriticality",
            description="Optional explicit criticality tier for this agent slot.",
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


class ConsoleLaunchDagRunRequest(StrictSchemaModel):
    """Single-call Console BFF request performing scope, lease, DAG, and CLI preflight."""

    request_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    prompt: Annotated[
        NonBlankDagRunDriverText,
        Field(min_length=1, description="Nonblank DAG-run objective prompt."),
    ]
    scope: Annotated[
        ForgeWorkspaceScope,
        Field(description="Revision-pinned Forge Workspace scope."),
    ]
    count: Annotated[
        UInt32,
        Field(
            ge=1,
            le=MAX_DAG_RUN_MEMBERS,
            description="Requested roster size (1..=12).",
        ),
    ]
    provider: Annotated[
        DagRunCoordinatorProvider,
        Field(description="Coordinator CLI provider (codex, agy, or claude)."),
    ]
    model_id: Annotated[
        NonBlankDagRunDriverText,
        Field(alias="modelId", min_length=1, description="Nonblank coordinator model identifier."),
    ]
    effect: Annotated[
        NonBlankDagRunDriverText,
        Field(min_length=1, description="Nonblank coordinator reasoning effort."),
    ]
    title: Annotated[
        str | None,
        Field(description="Optional explicit DAG-run title; omit so Orchestration derives it."),
    ]
    registered_scope: Annotated[
        ConsoleRegisteredScopeInputSchema | None,
        Field(
            alias="registeredScope",
            description="Optional client-observed Orchestration Workspace scope snapshot.",
        ),
    ]
    authority: Annotated[
        ConsoleDagRunAuthoritySchema | None,
        Field(description="Optional explicit Forge Writer Lease and participant proof."),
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
    execution_plan: Annotated[
        DagRunExecutionPlanKind | None,
        Field(
            alias="executionPlan",
            description="Optional canonical execution plan kind (GRAPH).",
        ),
    ]
    staffing_policy: Annotated[
        DagRunStaffingPolicyKind | None,
        Field(
            alias="staffingPolicy",
            description="Optional canonical staffing policy kind (AUTO or MANUAL).",
        ),
    ]
    approval_mode: Annotated[
        DagRunApprovalModeInput | None,
        Field(alias="approvalMode", description="Optional composer or wire CLI approval mode."),
    ]
    agent_slots: Annotated[
        list[ConsoleLaunchAgentSlotSchema] | None,
        Field(
            alias="agentSlots",
            max_length=MAX_DAG_RUN_MEMBERS,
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
    team_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="teamId",
            description="Optional Organization Team UUID staffing Coordinator, Workers, and Verifier.",
        ),
    ]
    organization_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="organizationId",
            description="Optional native Organization UUID owning teamId; requires teamId.",
        ),
    ]
    acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionInputSchema] | None,
        Field(
            alias="acceptanceCriteria",
            max_length=MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
            description="Optional declared acceptance criteria (at most 12, unique ids).",
        ),
    ]
    capture_baseline: Annotated[
        bool | None,
        Field(
            alias="captureBaseline",
            description="Optional request to capture a pre-run baseline for criterion evaluation.",
        ),
    ]
    task_lane: Annotated[
        DagRunTaskLane | None,
        Field(
            alias="taskLane",
            description="Optional G2 task-lane routing hint forwarded to Orchestration.",
        ),
    ]
    include_turn_context_pack: Annotated[
        bool,
        Field(
            alias="includeTurnContextPack",
            description="Opt-in flag to assemble a non-blocking G3 TurnContextPack during launch.",
        ),
    ]
    turn_context_pack_options: Annotated[
        ConsoleLaunchContextPackOptionsSchema | None,
        Field(
            alias="turnContextPackOptions",
            description="Optional G3 seed paths, project scope, and previouslyDelivered hashes.",
        ),
    ]
    mcp_servers: Annotated[
        list[LaunchDagRunMcpServerSchema] | None,
        Field(
            alias="mcpServers",
            max_length=MAX_DAG_RUN_MCP_SERVERS,
            description="Optional explicit MCP server override forwarded to Orchestration.",
        ),
    ]
    settlement_mode: Annotated[
        DagSettlementMode | None,
        Field(
            alias="settlementMode",
            description="Optional settlement lane override forwarded to Orchestration.",
        ),
    ]
    ceo_full_delegation: Annotated[
        bool | None,
        Field(
            alias="ceoFullDelegation",
            description="Whether the CEO delegated bounded degraded settlement authority.",
        ),
    ]
    allow_degraded_ceo_settlement: Annotated[
        bool | None,
        Field(
            alias="allowDegradedCeoSettlement",
            description="Whether eligible partial-roster degraded settlement is permitted.",
        ),
    ]

    @field_validator("acceptance_criteria")
    @classmethod
    def validate_acceptance_criteria(
        cls,
        value: list[DagRunAcceptanceCriterionInputSchema] | None,
    ) -> list[DagRunAcceptanceCriterionInputSchema] | None:
        """Reject duplicate ids in acceptanceCriteria.

        Args:
            value: Optional list of declared acceptance criteria.
        Return:
            Validated list or None.
        """
        result = require_unique_acceptance_criterion_ids(criteria=value)
        return result

    @field_validator("mcp_servers")
    @classmethod
    def validate_mcp_servers(
        cls,
        value: list[LaunchDagRunMcpServerSchema] | None,
    ) -> list[LaunchDagRunMcpServerSchema] | None:
        """Reject duplicate serverIds in mcpServers.

        Args:
            value: Optional list of declared DAG-run MCP servers.
        Return:
            Validated list or None.
        """
        result = require_unique_mcp_server_ids(servers=value)
        return result

    @model_validator(mode="after")
    def validate_organization_requires_team(self) -> Self:
        """Reject organizationId without the teamId it scopes.

        Args:
            None.
        Return:
            Validated launch request.
        """
        result = require_team_for_organization(
            organization_id=self.organization_id,
            team_id=self.team_id,
            request=self,
        )
        return result

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional Console launch keys.

        Args:
            value: Unvalidated Console DAG-run launch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONSOLE_LAUNCH_OPTIONAL_KEYS)
        return result


class ConsoleLaunchDagRunResponse(StrictSchemaModel):
    """Console BFF launch result combining Orchestration launch output and verified scope."""

    run: Annotated[DagRunSchema, Field(description="Canonical launched DAG-run readback.")]
    members: Annotated[
        list[DagRunMemberSchema],
        Field(description="Initial DAG-run roster admitted for the run."),
    ]
    driver_status: Annotated[
        DagRunDriverStatus,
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
    turn_context_pack: Annotated[
        TurnContextPackSchema | None,
        Field(
            alias="turnContextPack",
            description="Optional fail-open G3 TurnContextPack assembled during preflight.",
        ),
    ]
