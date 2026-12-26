"""Immutable command and result DTOs for autonomous DAG-run driver operations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunDto,
    DagRunMemberDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPermissionsDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_driver_types import (
    DagRunAcceptanceCriterionRequestDict,
    DagRunDriverControlResponseDict,
    LaunchAutonomousDagRunRequestDict,
    LaunchAutonomousDagRunResponseDict,
    LaunchDagRunAgentSlotRequestDict,
    LaunchDagRunMcpServerRequestDict,
    LaunchDagRunScopedRepositoryDict,
    LaunchDagRunScopedSourceDict,
    PauseAutonomousDagRunRequestDict,
    ResumeAutonomousDagRunRequestDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.filter_module.orchestration_filter import (
    LaunchDagRunAgentSlotOptionalFilter,
    LaunchDagRunMcpServerOptionalFilter,
    LaunchDagRunOptionalFilter,
    LaunchDagRunScopedRepositoryOptionalFilter,
    PauseDagRunOptionalFilter,
    ResumeDagRunOptionalFilter,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunTaskLaneEnum,
    DagRunTerminalDispositionEnum,
    DagSettlementModeEnum,
    SeatCriticalityEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import validate_json_object

_LAUNCH_SLOT_REQUEST_ADAPTER = TypeAdapter(LaunchDagRunAgentSlotRequestDict)
_LAUNCH_MCP_SERVER_REQUEST_ADAPTER = TypeAdapter(LaunchDagRunMcpServerRequestDict)
_LAUNCH_SCOPED_REPOSITORY_ADAPTER = TypeAdapter(LaunchDagRunScopedRepositoryDict)
_LAUNCH_SCOPED_SOURCE_ADAPTER = TypeAdapter(LaunchDagRunScopedSourceDict)
_LAUNCH_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(LaunchAutonomousDagRunRequestDict)
_PAUSE_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(PauseAutonomousDagRunRequestDict)
_RESUME_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(ResumeAutonomousDagRunRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchDagRunAgentSlotDto:
    """Immutable agent slot override forwarded during autonomous DAG-run launch."""

    role: DagRunLaunchSlotRoleEnum
    provider: DagRunLaunchSlotProviderEnum
    model_id: str
    effect: str
    objective: str | None
    persona_skill_id: str | None
    allow_subagents: bool
    write_files: tuple[str, ...] | None
    seat_criticality: SeatCriticalityEnum | None

    def to_dict(self) -> LaunchDagRunAgentSlotRequestDict:
        """Serialize one launch slot while omitting unset optional keys.

        Args:
            None.
        Return:
            Complete camelCase launch slot request dictionary.
        """
        base = LaunchDagRunAgentSlotRequestDict(
            role=self.role.value,
            provider=self.provider.value,
            modelId=self.model_id,
            effect=self.effect,
            allowSubagents=self.allow_subagents,
        )
        optional_fields = LaunchDagRunAgentSlotOptionalFilter(
            objective=self.objective,
            persona_skill_id=self.persona_skill_id,
            write_files=list(self.write_files) if self.write_files is not None else None,
            seat_criticality=self.seat_criticality,
        ).to_body()
        result = _LAUNCH_SLOT_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunAcceptanceCriterionInputDto:
    """Immutable acceptance criterion forwarded during autonomous DAG-run launch."""

    id: str
    text: str

    def to_dict(self) -> DagRunAcceptanceCriterionRequestDict:
        """Serialize one declared acceptance criterion.

        Args:
            None.
        Return:
            Complete camelCase acceptance criterion request dictionary.
        """
        result = DagRunAcceptanceCriterionRequestDict(id=self.id, text=self.text)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchDagRunMcpServerDto:
    """Immutable workspace-scoped MCP server entry forwarded on autonomous DAG-run launch."""

    server_id: str
    transport: McpRegistryTransportEnum
    command: str | None
    args: tuple[str, ...]
    url: str | None
    access_class: McpAccessClassEnum
    has_read_pin: bool

    def to_dict(self) -> LaunchDagRunMcpServerRequestDict:
        """Serialize one MCP server entry while omitting unset optional keys and empty args.

        Args:
            None.
        Return:
            Complete camelCase MCP server launch dictionary.
        """
        base = LaunchDagRunMcpServerRequestDict(
            serverId=self.server_id,
            transport=self.transport.value,
            accessClass=self.access_class.value,
        )
        optional_fields = LaunchDagRunMcpServerOptionalFilter(
            command=self.command,
            args=list(self.args) if self.args else None,
            url=self.url,
            has_read_pin=True if self.has_read_pin else None,
        ).to_body()
        result = _LAUNCH_MCP_SERVER_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchDagRunScopedRepositoryDto:
    """Immutable repository scope forwarded to Forge for exact source validation."""

    root: str
    expected_head_commit_oid: str
    untracked_paths: tuple[str, ...] | None

    def to_dict(self) -> LaunchDagRunScopedRepositoryDict:
        """Serialize a repository source scope without rewriting paths.

        Args:
            None.
        Return:
            Typed camelCase scoped repository dictionary.
        """
        base = LaunchDagRunScopedRepositoryDict(
            root=self.root,
            expectedHeadCommitOid=self.expected_head_commit_oid,
        )
        optional_fields = LaunchDagRunScopedRepositoryOptionalFilter(
            untracked_paths=(
                list(self.untracked_paths) if self.untracked_paths is not None else None
            ),
        ).to_body()
        result = _LAUNCH_SCOPED_REPOSITORY_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchDagRunScopedSourceDto:
    """Immutable explicit multi-repository source intent."""

    repositories: tuple[LaunchDagRunScopedRepositoryDto, ...]

    def to_dict(self) -> LaunchDagRunScopedSourceDict:
        """Serialize the complete typed repository scope.

        Args:
            None.
        Return:
            Typed camelCase scoped source dictionary.
        """
        value = LaunchDagRunScopedSourceDict(
            repositories=[repository.to_dict() for repository in self.repositories],
        )
        result = _LAUNCH_SCOPED_SOURCE_ADAPTER.validate_python(value, strict=True)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunExecutionContractDto:
    """Grouped execution style, plan, and staffing policy for autonomous DAG-run launch."""

    execution_style: DagRunExecutionStyleEnum | None
    execution_plan: ExecutionPlanKindEnum | None
    staffing_policy: StaffingPolicyKindEnum | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunForgeContextDto:
    """Grouped Forge workspace scope, source repositories, lease session, and participant."""

    scope: WorkspaceQueryScopeDto | None
    scoped_source: LaunchDagRunScopedSourceDto | None
    forge_session_id: UUID | None
    participant_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunWaveResumeSpecDto:
    """Grouped staged-wave continuation parameters carried across multi-wave DAG runs."""

    start_from_wave_index: UInt32 | None
    prior_wave_context: str | None
    reused_roster_names: tuple[str, ...] | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunTeamStaffingBindingDto:
    """Grouped Organization Team staffing binding requiring a non-null team_id."""

    team_id: UUID
    organization_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunCeoDelegationSpecDto:
    """Grouped settlement lane and CEO degraded-settlement delegation policy."""

    settlement_mode: DagSettlementModeEnum | None
    ceo_full_delegation: bool | None
    allow_degraded_ceo_settlement: bool | None


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchAutonomousDagRunCommandDto:
    """Immutable source command for launching an autonomous DAG run."""

    request_id: UUID
    title: str | None
    prompt: str
    execution_contract: DagRunExecutionContractDto
    count: UInt32
    coordinator_provider: CliEngineEnum
    coordinator_model_id: str
    coordinator_effect: str
    agent_slots: tuple[LaunchDagRunAgentSlotDto, ...] | None
    excluded_models: tuple[str, ...] | None
    approval_mode: ConsoleChatApprovalModeEnum | None
    permissions: ExecutionPermissionsDto | None
    default_worktree_path: str
    forge_context: DagRunForgeContextDto
    wave_resume: DagRunWaveResumeSpecDto | None
    team_binding: DagRunTeamStaffingBindingDto | None
    acceptance_criteria: tuple[DagRunAcceptanceCriterionInputDto, ...] | None
    capture_baseline: bool | None
    task_lane: DagRunTaskLaneEnum | None
    mcp_servers: tuple[LaunchDagRunMcpServerDto, ...] | None
    ceo_delegation: DagRunCeoDelegationSpecDto

    def to_dict(self) -> LaunchAutonomousDagRunRequestDict:
        """Serialize the launch command while omitting None optional wire keys.

        Args:
            None.
        Return:
            Complete camelCase autonomous DAG-run launch request dictionary.
        """
        base = LaunchAutonomousDagRunRequestDict(
            requestId=str(self.request_id),
            prompt=self.prompt,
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
            validate_json_object(value=self.forge_context.scope.to_dict())
            if self.forge_context.scope is not None
            else None
        )
        scoped_source_payload: JsonObject | None = (
            validate_json_object(value=self.forge_context.scoped_source.to_dict())
            if self.forge_context.scoped_source is not None
            else None
        )
        criteria_payloads: list[JsonObject] | None = (
            [
                validate_json_object(value=criterion.to_dict())
                for criterion in self.acceptance_criteria
            ]
            if self.acceptance_criteria is not None
            else None
        )
        mcp_server_payloads: list[JsonObject] | None = (
            [validate_json_object(value=server.to_dict()) for server in self.mcp_servers]
            if self.mcp_servers
            else None
        )
        wave_resume = self.wave_resume
        team_binding = self.team_binding
        optional_fields = LaunchDagRunOptionalFilter(
            title=self.title,
            execution_style=self.execution_contract.execution_style,
            execution_plan=self.execution_contract.execution_plan,
            staffing_policy=self.execution_contract.staffing_policy,
            agent_slots=slot_payloads,
            excluded_models=(
                list(self.excluded_models) if self.excluded_models is not None else None
            ),
            approval_mode=self.approval_mode,
            permissions=permissions_payload,
            scope=scope_payload,
            scoped_source=scoped_source_payload,
            forge_session_id=self.forge_context.forge_session_id,
            participant_id=self.forge_context.participant_id,
            start_from_wave_index=(
                wave_resume.start_from_wave_index if wave_resume is not None else None
            ),
            prior_wave_context=(
                wave_resume.prior_wave_context if wave_resume is not None else None
            ),
            reused_roster_names=(
                list(wave_resume.reused_roster_names)
                if wave_resume is not None and wave_resume.reused_roster_names is not None
                else None
            ),
            team_id=team_binding.team_id if team_binding is not None else None,
            organization_id=team_binding.organization_id if team_binding is not None else None,
            acceptance_criteria=criteria_payloads,
            capture_baseline=self.capture_baseline,
            task_lane=self.task_lane,
            mcp_servers=mcp_server_payloads,
            settlement_mode=self.ceo_delegation.settlement_mode,
            ceo_full_delegation=self.ceo_delegation.ceo_full_delegation,
            allow_degraded_ceo_settlement=self.ceo_delegation.allow_degraded_ceo_settlement,
        ).to_body()
        result = _LAUNCH_DAG_RUN_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseAutonomousDagRunCommandDto:
    """Immutable source command for pausing an autonomous DAG-run driver."""

    request_id: UUID | None

    def to_dict(self) -> PauseAutonomousDagRunRequestDict:
        """Serialize the pause command while omitting absent requestId.

        Args:
            None.
        Return:
            Complete camelCase pause request dictionary.
        """
        optional_fields = PauseDagRunOptionalFilter(request_id=self.request_id).to_body()
        result = _PAUSE_DAG_RUN_REQUEST_ADAPTER.validate_python(optional_fields, strict=True)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ResumeAutonomousDagRunCommandDto:
    """Immutable source command for resuming an autonomous DAG-run driver."""

    request_id: UUID
    default_worktree_path: str
    approval_mode: ConsoleChatApprovalModeEnum | None
    permissions: ExecutionPermissionsDto | None
    excluded_models: tuple[str, ...] | None
    forge_session_id: UUID | None

    def to_dict(self) -> ResumeAutonomousDagRunRequestDict:
        """Serialize the resume command while omitting unset optional keys.

        Args:
            None.
        Return:
            Complete camelCase resume request dictionary.
        """
        base = ResumeAutonomousDagRunRequestDict(
            requestId=str(self.request_id),
            defaultWorktreePath=self.default_worktree_path,
        )
        permissions_payload: JsonObject | None = (
            validate_json_object(value=self.permissions.to_dict())
            if self.permissions is not None
            else None
        )
        optional_fields = ResumeDagRunOptionalFilter(
            approval_mode=self.approval_mode,
            permissions=permissions_payload,
            excluded_models=(
                list(self.excluded_models) if self.excluded_models is not None else None
            ),
            forge_session_id=self.forge_session_id,
        ).to_body()
        result = _RESUME_DAG_RUN_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class LaunchAutonomousDagRunInnerDto:
    """Immutable result returned after launching or replaying an autonomous DAG run."""

    run: DagRunDto
    members: tuple[DagRunMemberDto, ...]
    driver_status: DagRunDriverStatusEnum
    replayed: bool

    def to_dict(self) -> LaunchAutonomousDagRunResponseDict:
        """Serialize the validated launch result preserving source member order.

        Args:
            None.
        Return:
            Complete autonomous DAG-run launch response dictionary.
        """
        result = LaunchAutonomousDagRunResponseDict(
            run=self.run.to_dict(),
            members=[member.to_dict() for member in self.members],
            driverStatus=self.driver_status,
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunDriverControlInnerDto:
    """Immutable result returned after pausing or resuming an autonomous DAG-run driver."""

    run: DagRunDto
    members: tuple[DagRunMemberDto, ...]
    driver_status: DagRunDriverStatusEnum
    terminal_disposition: DagRunTerminalDispositionEnum | None
    terminal_summary: str | None

    def to_dict(self) -> DagRunDriverControlResponseDict:
        """Serialize the validated pause or resume control result.

        Args:
            None.
        Return:
            Complete autonomous DAG-run driver control response dictionary.
        """
        result = DagRunDriverControlResponseDict(
            run=self.run.to_dict(),
            members=[member.to_dict() for member in self.members],
            driverStatus=self.driver_status,
            terminalDisposition=self.terminal_disposition,
            terminalSummary=self.terminal_summary,
        )
        return result
