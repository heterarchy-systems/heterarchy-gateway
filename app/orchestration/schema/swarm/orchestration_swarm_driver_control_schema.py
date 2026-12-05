"""Strict request and response contracts for autonomous Swarm pause and resume."""

from typing import Annotated

from pydantic import Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.swarm.swarm_driver_inner_dto import (
    PauseAutonomousSwarmCommandDto,
    ResumeAutonomousSwarmCommandDto,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    NonBlankSwarmDriverText,
    deduplicate_optional_models,
    fill_optional_wire_keys,
)
from app.orchestration.schema.swarm.orchestration_swarm_state_schema import (
    SwarmMemberSchema,
    SwarmRunSchema,
)
from app.orchestration.schema.types.swarm_types import (
    NonNilCanonicalSwarmUUID,
    SwarmApprovalModeInput,
    SwarmDriverStatus,
    SwarmTerminalDisposition,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    MAX_SWARM_TERMINAL_SUMMARY_CHARS,
)

_PAUSE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (("requestId", None),)
_RESUME_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("approvalMode", None),
    ("permissions", None),
    ("excludedModels", None),
    ("forgeSessionId", None),
)
_CONTROL_RESPONSE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("terminalDisposition", None),
    ("terminalSummary", None),
)


class PauseAutonomousSwarmRequest(StrictSchemaModel):
    """Pause an active backend autonomous Swarm driver without aborting the run."""

    request_id: Annotated[
        NonNilCanonicalSwarmUUID | None,
        Field(alias="requestId", description="Optional canonical non-nil pause request UUID."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional requestId is omitted.

        Args:
            value: Unvalidated pause JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_PAUSE_OPTIONAL_KEYS)
        return result

    def to_inner_dto(self) -> PauseAutonomousSwarmCommandDto:
        """Convert the validated pause request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable autonomous Swarm pause command DTO.
        """
        result = PauseAutonomousSwarmCommandDto(request_id=self.request_id)
        return result


class ResumeAutonomousSwarmRequest(StrictSchemaModel):
    """Resume an active paused or idle backend autonomous Swarm run."""

    request_id: Annotated[
        NonNilCanonicalSwarmUUID,
        Field(alias="requestId", description="Canonical non-nil resume request UUID."),
    ]
    default_worktree_path: Annotated[
        NonBlankSwarmDriverText,
        Field(
            alias="defaultWorktreePath",
            description="Nonblank host worktree directory path.",
            min_length=1,
        ),
    ]
    approval_mode: Annotated[
        SwarmApprovalModeInput | None,
        Field(alias="approvalMode", description="Optional CLI execution approval mode."),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Optional explicit execution permission flags."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description="Optional excluded model or family identifiers.",
        ),
    ]
    forge_session_id: Annotated[
        NonNilCanonicalSwarmUUID | None,
        Field(alias="forgeSessionId", description="Optional canonical non-nil Forge session UUID."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional resume fields are omitted.

        Args:
            value: Unvalidated resume JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_RESUME_OPTIONAL_KEYS)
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

    def to_inner_dto(self) -> ResumeAutonomousSwarmCommandDto:
        """Convert the validated resume request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable autonomous Swarm resume command DTO.
        """
        approval = (
            ConsoleChatApprovalModeEnum(self.approval_mode)
            if self.approval_mode is not None
            else None
        )
        permissions_dto = self.permissions.to_inner_dto() if self.permissions is not None else None
        result = ResumeAutonomousSwarmCommandDto(
            request_id=self.request_id,
            default_worktree_path=self.default_worktree_path,
            approval_mode=approval,
            permissions=permissions_dto,
            excluded_models=deduplicate_optional_models(values=self.excluded_models),
            forge_session_id=self.forge_session_id,
        )
        return result


class SwarmDriverControlResponse(StrictSchemaModel):
    """Autonomous Swarm pause or resume control response from Orchestration."""

    run: Annotated[SwarmRunSchema, Field(description="Current canonical Swarm run readback.")]
    members: Annotated[
        list[SwarmMemberSchema],
        Field(description="Current Swarm roster after driver control."),
    ]
    driver_status: Annotated[
        SwarmDriverStatus,
        Field(alias="driverStatus", description="Live autonomous driver status."),
    ]
    terminal_disposition: Annotated[
        SwarmTerminalDisposition | None,
        Field(
            alias="terminalDisposition",
            description="Optional terminal synthesis disposition recorded by the driver.",
        ),
    ]
    terminal_summary: Annotated[
        str | None,
        Field(
            alias="terminalSummary",
            max_length=MAX_SWARM_TERMINAL_SUMMARY_CHARS,
            description="Optional coordinator terminal synthesis summary recorded by the driver.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional terminalDisposition or terminalSummary is omitted.

        Args:
            value: Unvalidated driver control response JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONTROL_RESPONSE_OPTIONAL_KEYS)
        return result
