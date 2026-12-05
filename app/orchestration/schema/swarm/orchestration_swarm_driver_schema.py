"""Strict request and response contracts for autonomous Swarm launch operations."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.swarm.swarm_driver_inner_dto import (
    LaunchAutonomousSwarmCommandDto,
    LaunchSwarmAgentSlotDto,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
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
from app.orchestration.schema.types.orchestration_types import UInt32
from app.orchestration.schema.types.swarm_types import (
    NonNilCanonicalSwarmUUID,
    SwarmApprovalModeInput,
    SwarmCoordinatorProvider,
    SwarmDriverStatus,
    SwarmExecutionStyle,
    SwarmLaunchSlotProvider,
    SwarmLaunchSlotRole,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmExecutionStyleEnum,
    SwarmLaunchSlotProviderEnum,
    SwarmLaunchSlotRoleEnum,
)
from app.shared.types.wire_scalar_types import require_non_blank_str

type NonBlankSwarmDriverText = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="Swarm driver field")),
]

_SLOT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("objective", None),
    ("allowSubagents", False),
    ("writeFiles", None),
)
_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("executionStyle", None),
    ("agentSlots", None),
    ("excludedModels", None),
    ("approvalMode", None),
    ("permissions", None),
    ("scope", None),
    ("forgeSessionId", None),
    ("participantId", None),
    ("startFromWaveIndex", None),
    ("priorWaveContext", None),
    ("reusedRosterNames", None),
)


def fill_optional_wire_keys(
    *,
    value: JsonValue,
    defaults: tuple[tuple[str, JsonValue], ...],
) -> JsonValue:
    """Populate explicit defaults for omitted optional wire keys before strict validation."""
    if not isinstance(value, dict):
        return value
    normalized = dict(value)
    for key, fallback in defaults:
        if key not in normalized:
            normalized[key] = fallback
    result: JsonValue = normalized
    return result


def validate_optional_nonblank_list(
    *,
    values: list[str] | None,
    label: str,
) -> tuple[str, ...] | None:
    """Validate optional string lists while rejecting blank entries."""
    if values is None:
        return None
    cleaned: list[str] = []
    for item in values:
        trimmed = item.strip()
        if not trimmed:
            raise ValueError(f"{label} entries must not be blank")
        cleaned.append(trimmed)
    return tuple(cleaned)


def deduplicate_optional_models(*, values: list[str] | None) -> tuple[str, ...] | None:
    """Validate and deduplicate optional excluded model identifiers."""
    validated = validate_optional_nonblank_list(values=values, label="Excluded model identifier")
    if validated is None:
        return None
    return tuple(dict.fromkeys(validated))


class LaunchSwarmAgentSlotSchema(StrictSchemaModel):
    """Explicit role/model slot specification accepted by autonomous Swarm launch."""

    role: Annotated[
        SwarmLaunchSlotRole,
        Field(description="Closed Swarm slot role accepted by launch."),
    ]
    provider: Annotated[
        SwarmLaunchSlotProvider,
        Field(description="Target CLI provider or auto selection."),
    ]
    model_id: Annotated[
        NonBlankSwarmDriverText,
        Field(alias="modelId", description="Nonblank target model identifier.", min_length=1),
    ]
    effect: Annotated[
        NonBlankSwarmDriverText,
        Field(description="Nonblank reasoning effort level.", min_length=1),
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
            description="Optional declared write file paths owned by this slot.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults when optional slot fields are omitted.

        Args:
            value: Unvalidated launch slot JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_SLOT_OPTIONAL_KEYS)
        return result

    @field_validator("write_files")
    @classmethod
    def validate_write_files(cls, value: list[str] | None) -> list[str] | None:
        """Reject blank write file entries when writeFiles is provided.

        Args:
            value: Optional list of write file paths.
        Return:
            Validated list of write file paths or None.
        """
        _ = validate_optional_nonblank_list(values=value, label="Slot write file path")
        result = value
        return result

    def to_inner_dto(self) -> LaunchSwarmAgentSlotDto:
        """Convert the validated slot schema into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable launch agent slot DTO.
        """
        write_files = validate_optional_nonblank_list(
            values=self.write_files,
            label="Slot write file path",
        )
        result = LaunchSwarmAgentSlotDto(
            role=SwarmLaunchSlotRoleEnum(self.role),
            provider=SwarmLaunchSlotProviderEnum(self.provider),
            model_id=self.model_id,
            effect=self.effect,
            objective=self.objective,
            allow_subagents=self.allow_subagents,
            write_files=write_files,
        )
        return result


class LaunchAutonomousSwarmRequest(StrictSchemaModel):
    """Launch or replay a backend-driven autonomous Swarm run in Orchestration."""

    request_id: Annotated[
        NonNilCanonicalSwarmUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    title: Annotated[
        NonBlankSwarmDriverText | None,
        Field(description="Optional nonblank display title for the Swarm run."),
    ]
    prompt: Annotated[
        NonBlankSwarmDriverText,
        Field(description="Nonblank objective prompt for the autonomous Swarm.", min_length=1),
    ]
    mode: Annotated[
        SwarmRunModeRequestSchema,
        Field(description="Standalone or DAG-node hybrid Swarm execution mode."),
    ]
    execution_style: Annotated[
        SwarmExecutionStyle | None,
        Field(alias="executionStyle", description="Optional autonomous execution style override."),
    ]
    count: Annotated[
        UInt32,
        Field(
            description="Requested roster size accepted by Orchestration (1..=12).",
            ge=1,
            le=MAX_SWARM_RUN_MEMBERS,
        ),
    ]
    coordinator_provider: Annotated[
        SwarmCoordinatorProvider,
        Field(alias="coordinatorProvider", description="Coordinator CLI provider."),
    ]
    coordinator_model_id: Annotated[
        NonBlankSwarmDriverText,
        Field(
            alias="coordinatorModelId",
            description="Nonblank coordinator model identifier.",
            min_length=1,
        ),
    ]
    coordinator_effect: Annotated[
        NonBlankSwarmDriverText,
        Field(
            alias="coordinatorEffect",
            description="Nonblank coordinator reasoning effort.",
            min_length=1,
        ),
    ]
    agent_slots: Annotated[
        list[LaunchSwarmAgentSlotSchema] | None,
        Field(alias="agentSlots", description="Optional explicit roster slot overrides."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model or family identifiers."),
    ]
    approval_mode: Annotated[
        SwarmApprovalModeInput | None,
        Field(alias="approvalMode", description="Optional CLI execution approval mode."),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Optional explicit execution permission flags."),
    ]
    default_worktree_path: Annotated[
        NonBlankSwarmDriverText,
        Field(
            alias="defaultWorktreePath",
            description="Nonblank host worktree directory path.",
            min_length=1,
        ),
    ]
    scope: Annotated[
        WorkspaceQueryScopeSchema | None,
        Field(description="Optional operator-owned Workspace scope proof."),
    ]
    forge_session_id: Annotated[
        NonNilCanonicalSwarmUUID | None,
        Field(alias="forgeSessionId", description="Optional canonical non-nil Forge session UUID."),
    ]
    participant_id: Annotated[
        NonNilCanonicalSwarmUUID | None,
        Field(
            alias="participantId",
            description="Optional canonical non-nil Workspace participant UUID.",
        ),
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
        """Supply explicit None when optional launch keys are omitted.

        Args:
            value: Unvalidated autonomous Swarm launch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_LAUNCH_OPTIONAL_KEYS)
        return result

    @field_validator("excluded_models")
    @classmethod
    def validate_excluded_models(cls, value: list[str] | None) -> list[str] | None:
        """Reject blank entries in excludedModels.

        Args:
            value: Optional list of excluded model identifiers.
        Return:
            Validated list or None.
        """
        _ = deduplicate_optional_models(values=value)
        result = value
        return result

    @field_validator("reused_roster_names")
    @classmethod
    def validate_reused_roster_names(cls, value: list[str] | None) -> list[str] | None:
        """Reject blank entries in reusedRosterNames.

        Args:
            value: Optional list of reused roster names.
        Return:
            Validated list or None.
        """
        _ = validate_optional_nonblank_list(values=value, label="Reused roster name")
        result = value
        return result

    def to_inner_dto(self) -> LaunchAutonomousSwarmCommandDto:
        """Convert the validated launch request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable autonomous Swarm launch command DTO.
        """
        scope = self.scope
        scope_dto = (
            WorkspaceQueryScopeDto(
                workspace_id=scope.workspace_id,
                location_id=scope.location_id,
                location_revision=scope.location_revision,
                workspace_revision=scope.workspace_revision,
                locator=scope.locator,
            )
            if scope is not None
            else None
        )
        slots_dto = (
            tuple(slot.to_inner_dto() for slot in self.agent_slots)
            if self.agent_slots is not None
            else None
        )
        permissions_dto = self.permissions.to_inner_dto() if self.permissions is not None else None
        style = (
            SwarmExecutionStyleEnum(self.execution_style)
            if self.execution_style is not None
            else None
        )
        approval = (
            ConsoleChatApprovalModeEnum(self.approval_mode)
            if self.approval_mode is not None
            else None
        )
        result = LaunchAutonomousSwarmCommandDto(
            request_id=self.request_id,
            title=self.title,
            prompt=self.prompt,
            mode=self.mode.to_inner_dto(),
            execution_style=style,
            count=self.count,
            coordinator_provider=CliEngineEnum(self.coordinator_provider),
            coordinator_model_id=self.coordinator_model_id,
            coordinator_effect=self.coordinator_effect,
            agent_slots=slots_dto,
            excluded_models=deduplicate_optional_models(values=self.excluded_models),
            approval_mode=approval,
            permissions=permissions_dto,
            default_worktree_path=self.default_worktree_path,
            scope=scope_dto,
            forge_session_id=self.forge_session_id,
            participant_id=self.participant_id,
            start_from_wave_index=self.start_from_wave_index,
            prior_wave_context=self.prior_wave_context,
            reused_roster_names=validate_optional_nonblank_list(
                values=self.reused_roster_names,
                label="Reused roster name",
            ),
        )
        return result


class LaunchAutonomousSwarmResponse(StrictSchemaModel):
    """Autonomous Swarm launch or idempotent replay response from Orchestration."""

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
