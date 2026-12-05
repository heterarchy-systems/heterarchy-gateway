"""Immutable command and result DTOs for autonomous Swarm driver operations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPermissionsDto,
)
from app.orchestration.application.inner_dto.swarm.swarm_state_inner_dto import (
    SwarmChannelDto,
    SwarmMemberDto,
    SwarmRunDto,
    SwarmRunModeDto,
)
from app.orchestration.application.inner_dto.types.swarm.swarm_driver_types import (
    LaunchAutonomousSwarmRequestDict,
    LaunchAutonomousSwarmResponseDict,
    LaunchSwarmAgentSlotRequestDict,
    PauseAutonomousSwarmRequestDict,
    ResumeAutonomousSwarmRequestDict,
    SwarmDriverControlResponseDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.filter_module.orchestration_filter import (
    LaunchSwarmAgentSlotOptionalFilter,
    LaunchSwarmOptionalFilter,
    PauseSwarmOptionalFilter,
    ResumeSwarmOptionalFilter,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmExecutionStyleEnum,
    SwarmLaunchSlotProviderEnum,
    SwarmLaunchSlotRoleEnum,
    SwarmTerminalDispositionEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import validate_json_object

_LAUNCH_SLOT_REQUEST_ADAPTER = TypeAdapter(LaunchSwarmAgentSlotRequestDict)
_LAUNCH_SWARM_REQUEST_ADAPTER = TypeAdapter(LaunchAutonomousSwarmRequestDict)
_PAUSE_SWARM_REQUEST_ADAPTER = TypeAdapter(PauseAutonomousSwarmRequestDict)
_RESUME_SWARM_REQUEST_ADAPTER = TypeAdapter(ResumeAutonomousSwarmRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchSwarmAgentSlotDto:
    """Immutable agent slot override forwarded during autonomous Swarm launch."""

    role: SwarmLaunchSlotRoleEnum
    provider: SwarmLaunchSlotProviderEnum
    model_id: str
    effect: str
    objective: str | None
    allow_subagents: bool
    write_files: tuple[str, ...] | None

    def to_dict(self) -> LaunchSwarmAgentSlotRequestDict:
        """Serialize one launch slot while omitting unset optional keys.

        Args:
            None.
        Return:
            Complete camelCase launch slot request dictionary.
        """
        base = LaunchSwarmAgentSlotRequestDict(
            role=self.role.value,
            provider=self.provider.value,
            modelId=self.model_id,
            effect=self.effect,
            allowSubagents=self.allow_subagents,
        )
        optional_fields = LaunchSwarmAgentSlotOptionalFilter(
            objective=self.objective,
            write_files=list(self.write_files) if self.write_files is not None else None,
        ).to_body()
        result = _LAUNCH_SLOT_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchAutonomousSwarmCommandDto:
    """Immutable source command for launching an autonomous Swarm run."""

    request_id: UUID
    title: str | None
    prompt: str
    mode: SwarmRunModeDto
    execution_style: SwarmExecutionStyleEnum | None
    count: UInt32
    coordinator_provider: CliEngineEnum
    coordinator_model_id: str
    coordinator_effect: str
    agent_slots: tuple[LaunchSwarmAgentSlotDto, ...] | None
    excluded_models: tuple[str, ...] | None
    approval_mode: ConsoleChatApprovalModeEnum | None
    permissions: ExecutionPermissionsDto | None
    default_worktree_path: str
    scope: WorkspaceQueryScopeDto | None
    forge_session_id: UUID | None
    participant_id: UUID | None
    start_from_wave_index: UInt32 | None
    prior_wave_context: str | None
    reused_roster_names: tuple[str, ...] | None

    def to_dict(self) -> LaunchAutonomousSwarmRequestDict:
        """Serialize the launch command while omitting None optional wire keys.

        Args:
            None.
        Return:
            Complete camelCase autonomous Swarm launch request dictionary.
        """
        base = LaunchAutonomousSwarmRequestDict(
            requestId=str(self.request_id),
            prompt=self.prompt,
            mode=self.mode.to_request_dict(),
            count=self.count,
            coordinatorProvider=self.coordinator_provider.value,
            coordinatorModelId=self.coordinator_model_id,
            coordinatorEffect=self.coordinator_effect,
            defaultWorktreePath=self.default_worktree_path,
        )
        slot_payloads: list[JsonObject] | None = (
            [validate_json_object(value=slot.to_dict()) for slot in self.agent_slots]
            if self.agent_slots is not None
            else None
        )
        permissions_payload: JsonObject | None = (
            validate_json_object(value=self.permissions.to_dict())
            if self.permissions is not None
            else None
        )
        scope_payload: JsonObject | None = (
            validate_json_object(value=self.scope.to_dict()) if self.scope is not None else None
        )
        optional_fields = LaunchSwarmOptionalFilter(
            title=self.title,
            execution_style=self.execution_style,
            agent_slots=slot_payloads,
            excluded_models=(
                list(self.excluded_models) if self.excluded_models is not None else None
            ),
            approval_mode=self.approval_mode,
            permissions=permissions_payload,
            scope=scope_payload,
            forge_session_id=self.forge_session_id,
            participant_id=self.participant_id,
            start_from_wave_index=self.start_from_wave_index,
            prior_wave_context=self.prior_wave_context,
            reused_roster_names=(
                list(self.reused_roster_names) if self.reused_roster_names is not None else None
            ),
        ).to_body()
        result = _LAUNCH_SWARM_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseAutonomousSwarmCommandDto:
    """Immutable source command for pausing an autonomous Swarm driver."""

    request_id: UUID | None

    def to_dict(self) -> PauseAutonomousSwarmRequestDict:
        """Serialize the pause command while omitting absent requestId.

        Args:
            None.
        Return:
            Complete camelCase pause request dictionary.
        """
        optional_fields = PauseSwarmOptionalFilter(request_id=self.request_id).to_body()
        result = _PAUSE_SWARM_REQUEST_ADAPTER.validate_python(optional_fields, strict=True)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ResumeAutonomousSwarmCommandDto:
    """Immutable source command for resuming an autonomous Swarm driver."""

    request_id: UUID
    default_worktree_path: str
    approval_mode: ConsoleChatApprovalModeEnum | None
    permissions: ExecutionPermissionsDto | None
    excluded_models: tuple[str, ...] | None
    forge_session_id: UUID | None

    def to_dict(self) -> ResumeAutonomousSwarmRequestDict:
        """Serialize the resume command while omitting unset optional keys.

        Args:
            None.
        Return:
            Complete camelCase resume request dictionary.
        """
        base = ResumeAutonomousSwarmRequestDict(
            requestId=str(self.request_id),
            defaultWorktreePath=self.default_worktree_path,
        )
        permissions_payload: JsonObject | None = (
            validate_json_object(value=self.permissions.to_dict())
            if self.permissions is not None
            else None
        )
        optional_fields = ResumeSwarmOptionalFilter(
            approval_mode=self.approval_mode,
            permissions=permissions_payload,
            excluded_models=(
                list(self.excluded_models) if self.excluded_models is not None else None
            ),
            forge_session_id=self.forge_session_id,
        ).to_body()
        result = _RESUME_SWARM_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchAutonomousSwarmInnerDto:
    """Immutable result returned after launching or replaying an autonomous Swarm run."""

    run: SwarmRunDto
    main_channel: SwarmChannelDto
    members: tuple[SwarmMemberDto, ...]
    driver_status: SwarmDriverStatusEnum
    replayed: bool

    def to_dict(self) -> LaunchAutonomousSwarmResponseDict:
        """Serialize the validated launch result preserving source member order.

        Args:
            None.
        Return:
            Complete autonomous Swarm launch response dictionary.
        """
        result = LaunchAutonomousSwarmResponseDict(
            run=self.run.to_dict(),
            mainChannel=self.main_channel.to_dict(),
            members=[member.to_dict() for member in self.members],
            driverStatus=self.driver_status,
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SwarmDriverControlInnerDto:
    """Immutable result returned after pausing or resuming an autonomous Swarm driver."""

    run: SwarmRunDto
    members: tuple[SwarmMemberDto, ...]
    driver_status: SwarmDriverStatusEnum
    terminal_disposition: SwarmTerminalDispositionEnum | None
    terminal_summary: str | None

    def to_dict(self) -> SwarmDriverControlResponseDict:
        """Serialize the validated pause or resume control result.

        Args:
            None.
        Return:
            Complete autonomous Swarm driver control response dictionary.
        """
        result = SwarmDriverControlResponseDict(
            run=self.run.to_dict(),
            members=[member.to_dict() for member in self.members],
            driverStatus=self.driver_status,
            terminalDisposition=self.terminal_disposition,
            terminalSummary=self.terminal_summary,
        )
        return result
