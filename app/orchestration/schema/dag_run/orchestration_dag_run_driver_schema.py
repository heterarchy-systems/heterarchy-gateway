"""Strict request and response contracts for autonomous DAG-run launch operations."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_driver_inner_dto import (
    DagRunAcceptanceCriterionInputDto,
    DagRunCeoDelegationSpecDto,
    DagRunExecutionContractDto,
    DagRunForgeContextDto,
    DagRunTeamStaffingBindingDto,
    DagRunWaveResumeSpecDto,
    LaunchAutonomousDagRunCommandDto,
    LaunchDagRunAgentSlotDto,
    LaunchDagRunScopedRepositoryDto,
    LaunchDagRunScopedSourceDto,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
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
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunAcceptanceCriterionId,
    DagRunAcceptanceCriterionText,
    DagRunApprovalModeInput,
    DagRunCoordinatorProvider,
    DagRunDriverStatus,
    DagRunExecutionPlanKind,
    DagRunExecutionStyle,
    DagRunLaunchSlotProvider,
    DagRunLaunchSlotRole,
    DagRunStaffingPolicyKind,
    DagRunTaskLane,
    DagSettlementMode,
    NonBlankDagRunDriverText,
    NonNilCanonicalDagRunUUID,
    SeatCriticality,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
    MAX_DAG_RUN_MCP_SERVERS,
    MAX_DAG_RUN_SCOPED_REPOSITORIES,
    MAX_DAG_RUN_SCOPED_UNTRACKED_PATHS,
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunTaskLaneEnum,
    DagSettlementModeEnum,
    SeatCriticalityEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import (
    OptionalPersonaSkillIdInput,
    fill_optional_wire_keys,
)

_SLOT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("objective", None),
    ("personaSkillId", None),
    ("allowSubagents", False),
    ("writeFiles", None),
    ("seatCriticality", None),
)
_SCOPED_REPOSITORY_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (("untrackedPaths", None),)
_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("executionStyle", None),
    ("executionPlan", None),
    ("staffingPolicy", None),
    ("agentSlots", None),
    ("excludedModels", None),
    ("approvalMode", None),
    ("permissions", None),
    ("scope", None),
    ("scopedSource", None),
    ("forgeSessionId", None),
    ("participantId", None),
    ("startFromWaveIndex", None),
    ("priorWaveContext", None),
    ("reusedRosterNames", None),
    ("teamId", None),
    ("organizationId", None),
    ("acceptanceCriteria", None),
    ("captureBaseline", None),
    ("taskLane", None),
    ("mcpServers", None),
    ("settlementMode", None),
    ("ceoFullDelegation", None),
    ("allowDegradedCeoSettlement", None),
)
_READ_ONLY_SLOT_ROLES: tuple[DagRunLaunchSlotRoleEnum, ...] = (
    DagRunLaunchSlotRoleEnum.RESEARCHER,
    DagRunLaunchSlotRoleEnum.REVIEWER,
    DagRunLaunchSlotRoleEnum.SYNTHESIZER,
)


def _enforce_read_only_slot_write_files(
    *,
    role: DagRunLaunchSlotRoleEnum,
    write_files: list[str] | None,
) -> None:
    """Reject declared writeFiles on first-class read-only roles fail-closed.

    Args:
        role: Validated launch slot role enum.
        write_files: Optional list of declared write file paths.
    Return:
        None when the slot respects read-only role boundaries.
    """
    if role in _READ_ONLY_SLOT_ROLES and write_files:
        raise ValueError(f"Role '{role.value}' is read-only and must not declare writeFiles")


def validate_optional_nonblank_list(
    *,
    values: list[str] | None,
    label: str,
) -> tuple[str, ...] | None:
    """Validate optional string lists while rejecting blank entries.

    Args:
        values: Optional list of string entries supplied on the request.
        label: Field label used in validation errors.
    Return:
        Tuple of trimmed non-blank strings or None.
    """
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
    """Validate and deduplicate optional excluded model identifiers.

    Args:
        values: Optional list of excluded model identifier strings.
    Return:
        Order-preserving deduplicated tuple of model identifiers or None.
    """
    validated = validate_optional_nonblank_list(values=values, label="Excluded model identifier")
    if validated is None:
        return None
    return tuple(dict.fromkeys(validated))


class DagRunAcceptanceCriterionInputSchema(StrictSchemaModel):
    """One declared acceptance criterion accepted by autonomous DAG-run launch."""

    id: Annotated[
        DagRunAcceptanceCriterionId,
        Field(description="Criterion id matching ^[a-z0-9][a-z0-9-]{0,31}$, unique per run."),
    ]
    text: Annotated[
        DagRunAcceptanceCriterionText,
        Field(description="One-line criterion text of 1..=400 characters."),
    ]

    def to_inner_dto(self) -> DagRunAcceptanceCriterionInputDto:
        """Convert the validated criterion into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable acceptance criterion DTO.
        """
        result = DagRunAcceptanceCriterionInputDto(id=self.id, text=self.text)
        return result


def require_unique_acceptance_criterion_ids(
    *,
    criteria: list[DagRunAcceptanceCriterionInputSchema] | None,
) -> list[DagRunAcceptanceCriterionInputSchema] | None:
    """Reject duplicate acceptance criterion ids within one launch request.

    Args:
        criteria: Optional validated acceptance criteria list.
    Return:
        The unchanged criteria list or None.
    """
    if criteria is None:
        return None
    ids = [criterion.id for criterion in criteria]
    if len(set(ids)) != len(ids):
        raise ValueError("Acceptance criterion ids must be unique")
    result = criteria
    return result


def require_team_for_organization[RequestT](
    *,
    organization_id: UUID | None,
    team_id: UUID | None,
    request: RequestT,
) -> RequestT:
    """Reject a DagRun launch naming organizationId without teamId.

    Args:
        organization_id: Optional native Organization UUID.
        team_id: Optional Organization Team UUID.
        request: Launch request returned unchanged when valid.
    Return:
        The unchanged launch request.
    """
    if organization_id is not None and team_id is None:
        raise ValueError("organizationId requires teamId")
    result = request
    return result


class LaunchDagRunAgentSlotSchema(StrictSchemaModel):
    """Explicit role/model slot specification accepted by autonomous DAG-run launch."""

    role: Annotated[
        DagRunLaunchSlotRole,
        Field(description="Closed DAG-run slot role accepted by launch."),
    ]
    provider: Annotated[
        DagRunLaunchSlotProvider,
        Field(description="Target CLI provider or auto selection."),
    ]
    model_id: Annotated[
        NonBlankDagRunDriverText,
        Field(alias="modelId", description="Nonblank target model identifier.", min_length=1),
    ]
    effect: Annotated[
        NonBlankDagRunDriverText,
        Field(description="Nonblank reasoning effort level.", min_length=1),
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
            description="Optional declared write file paths owned by this slot.",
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

    @model_validator(mode="after")
    def validate_read_only_role_boundaries(self) -> Self:
        """Reject workspace write declarations on read-only slots fail-closed.

        Args:
            None.
        Return:
            Validated LaunchDagRunAgentSlotSchema instance.
        """
        _enforce_read_only_slot_write_files(
            role=DagRunLaunchSlotRoleEnum(self.role),
            write_files=self.write_files,
        )
        result = self
        return result

    def to_inner_dto(self) -> LaunchDagRunAgentSlotDto:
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
        result = LaunchDagRunAgentSlotDto(
            role=DagRunLaunchSlotRoleEnum(self.role),
            provider=DagRunLaunchSlotProviderEnum(self.provider),
            model_id=self.model_id,
            effect=self.effect,
            objective=self.objective,
            persona_skill_id=self.persona_skill_id,
            allow_subagents=self.allow_subagents,
            write_files=write_files,
            seat_criticality=(
                SeatCriticalityEnum(self.seat_criticality)
                if self.seat_criticality is not None
                else None
            ),
        )
        return result


class LaunchDagRunScopedRepositorySchema(StrictSchemaModel):
    """One Workspace-relative repository root and explicitly selected untracked files."""

    root: Annotated[
        NonBlankDagRunDriverText,
        Field(
            description="Workspace-relative Git repository root validated by Forge.",
            max_length=4096,
        ),
    ]
    expected_head_commit_oid: Annotated[
        str,
        Field(
            alias="expectedHeadCommitOid",
            description="Canonical lowercase SHA-1 HEAD observed for the repository.",
            pattern=r"^[0-9a-f]{40}$",
        ),
    ]
    untracked_paths: Annotated[
        list[Annotated[NonBlankDagRunDriverText, Field(max_length=4096)]] | None,
        Field(
            alias="untrackedPaths",
            description="Explicit Workspace-relative untracked source paths, if any.",
            max_length=MAX_DAG_RUN_SCOPED_UNTRACKED_PATHS,
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Normalize omitted untrackedPaths without changing the source list.

        Args:
            value: Unvalidated scoped repository JSON payload.
        Return:
            Payload with the optional wire key explicitly represented.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_SCOPED_REPOSITORY_OPTIONAL_KEYS,
        )
        return result

    def to_inner_dto(self) -> LaunchDagRunScopedRepositoryDto:
        """Convert the validated repository source into an immutable DTO.

        Args:
            None.
        Return:
            Typed repository scope for the Orchestration wire adapter.
        """
        result = LaunchDagRunScopedRepositoryDto(
            root=self.root,
            expected_head_commit_oid=self.expected_head_commit_oid,
            untracked_paths=(
                tuple(self.untracked_paths) if self.untracked_paths is not None else None
            ),
        )
        return result


class LaunchDagRunScopedSourceSchema(StrictSchemaModel):
    """Bounded explicit multi-repository source intent forwarded to Forge."""

    repositories: Annotated[
        list[LaunchDagRunScopedRepositorySchema],
        Field(
            description="Exact repository roots to snapshot from the registered Workspace.",
            min_length=1,
            max_length=MAX_DAG_RUN_SCOPED_REPOSITORIES,
        ),
    ]

    def to_inner_dto(self) -> LaunchDagRunScopedSourceDto:
        """Convert the validated source intent into an immutable DTO.

        Args:
            None.
        Return:
            Typed scoped source for the Orchestration wire adapter.
        """
        result = LaunchDagRunScopedSourceDto(
            repositories=tuple(repository.to_inner_dto() for repository in self.repositories),
        )
        return result


class LaunchAutonomousDagRunRequest(StrictSchemaModel):
    """Launch or replay a backend-driven autonomous DAG run in Orchestration."""

    request_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    title: Annotated[
        NonBlankDagRunDriverText | None,
        Field(description="Optional nonblank display title for the DAG run."),
    ]
    prompt: Annotated[
        NonBlankDagRunDriverText,
        Field(description="Nonblank objective prompt for the autonomous DAG run.", min_length=1),
    ]
    execution_style: Annotated[
        DagRunExecutionStyle | None,
        Field(alias="executionStyle", description="Optional autonomous execution style override."),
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
    count: Annotated[
        UInt32,
        Field(
            description="Requested roster size accepted by Orchestration (1..=12).",
            ge=1,
            le=MAX_DAG_RUN_MEMBERS,
        ),
    ]
    coordinator_provider: Annotated[
        DagRunCoordinatorProvider,
        Field(alias="coordinatorProvider", description="Coordinator CLI provider."),
    ]
    coordinator_model_id: Annotated[
        NonBlankDagRunDriverText,
        Field(
            alias="coordinatorModelId",
            description="Nonblank coordinator model identifier.",
            min_length=1,
        ),
    ]
    coordinator_effect: Annotated[
        NonBlankDagRunDriverText,
        Field(
            alias="coordinatorEffect",
            description="Nonblank coordinator reasoning effort.",
            min_length=1,
        ),
    ]
    agent_slots: Annotated[
        list[LaunchDagRunAgentSlotSchema] | None,
        Field(alias="agentSlots", description="Optional explicit roster slot overrides."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model or family identifiers."),
    ]
    approval_mode: Annotated[
        DagRunApprovalModeInput | None,
        Field(alias="approvalMode", description="Optional CLI execution approval mode."),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Optional explicit execution permission flags."),
    ]
    default_worktree_path: Annotated[
        NonBlankDagRunDriverText,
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
    scoped_source: Annotated[
        LaunchDagRunScopedSourceSchema | None,
        Field(
            alias="scopedSource",
            description="Optional explicit read-only Forge source snapshot scope.",
        ),
    ]
    forge_session_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(alias="forgeSessionId", description="Optional canonical non-nil Forge session UUID."),
    ]
    participant_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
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
            description="Optional G2 task-lane routing hint for role model and effect selection.",
        ),
    ]
    mcp_servers: Annotated[
        list[LaunchDagRunMcpServerSchema] | None,
        Field(
            alias="mcpServers",
            max_length=MAX_DAG_RUN_MCP_SERVERS,
            description="Optional workspace-scoped R2 MCP server definitions (at most 16).",
        ),
    ]
    settlement_mode: Annotated[
        DagSettlementMode | None,
        Field(
            alias="settlementMode",
            description="Optional settlement lane override (forge commit vs structured receipt).",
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

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional launch keys are omitted.

        Args:
            value: Unvalidated autonomous DAG-run launch JSON payload.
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

    def to_inner_dto(self) -> LaunchAutonomousDagRunCommandDto:
        """Convert the validated launch request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable autonomous DAG-run launch command DTO.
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
        scoped_source_dto = (
            self.scoped_source.to_inner_dto() if self.scoped_source is not None else None
        )
        slots_dto = (
            tuple(slot.to_inner_dto() for slot in self.agent_slots)
            if self.agent_slots is not None
            else None
        )
        permissions_dto = self.permissions.to_inner_dto() if self.permissions is not None else None
        style = (
            DagRunExecutionStyleEnum(self.execution_style)
            if self.execution_style is not None
            else None
        )
        execution_plan = (
            ExecutionPlanKindEnum(self.execution_plan) if self.execution_plan is not None else None
        )
        staffing_policy = (
            StaffingPolicyKindEnum(self.staffing_policy)
            if self.staffing_policy is not None
            else None
        )
        approval = (
            ConsoleChatApprovalModeEnum(self.approval_mode)
            if self.approval_mode is not None
            else None
        )
        reused_roster = validate_optional_nonblank_list(
            values=self.reused_roster_names,
            label="Reused roster name",
        )
        has_wave_resume = (
            self.start_from_wave_index is not None
            or self.prior_wave_context is not None
            or reused_roster is not None
        )
        wave_resume_dto = (
            DagRunWaveResumeSpecDto(
                start_from_wave_index=self.start_from_wave_index,
                prior_wave_context=self.prior_wave_context,
                reused_roster_names=reused_roster,
            )
            if has_wave_resume
            else None
        )
        team_binding_dto = (
            DagRunTeamStaffingBindingDto(
                team_id=self.team_id,
                organization_id=self.organization_id,
            )
            if self.team_id is not None
            else None
        )
        result = LaunchAutonomousDagRunCommandDto(
            request_id=self.request_id,
            title=self.title,
            prompt=self.prompt,
            execution_contract=DagRunExecutionContractDto(
                execution_style=style,
                execution_plan=execution_plan,
                staffing_policy=staffing_policy,
            ),
            count=self.count,
            coordinator_provider=CliEngineEnum(self.coordinator_provider),
            coordinator_model_id=self.coordinator_model_id,
            coordinator_effect=self.coordinator_effect,
            agent_slots=slots_dto,
            excluded_models=deduplicate_optional_models(values=self.excluded_models),
            approval_mode=approval,
            permissions=permissions_dto,
            default_worktree_path=self.default_worktree_path,
            forge_context=DagRunForgeContextDto(
                scope=scope_dto,
                scoped_source=scoped_source_dto,
                forge_session_id=self.forge_session_id,
                participant_id=self.participant_id,
            ),
            wave_resume=wave_resume_dto,
            team_binding=team_binding_dto,
            acceptance_criteria=(
                tuple(criterion.to_inner_dto() for criterion in self.acceptance_criteria)
                if self.acceptance_criteria is not None
                else None
            ),
            capture_baseline=self.capture_baseline,
            task_lane=(DagRunTaskLaneEnum(self.task_lane) if self.task_lane is not None else None),
            mcp_servers=(
                tuple(server.to_inner_dto() for server in self.mcp_servers)
                if self.mcp_servers is not None
                else None
            ),
            ceo_delegation=DagRunCeoDelegationSpecDto(
                settlement_mode=(
                    DagSettlementModeEnum(self.settlement_mode)
                    if self.settlement_mode is not None
                    else None
                ),
                ceo_full_delegation=self.ceo_full_delegation,
                allow_degraded_ceo_settlement=self.allow_degraded_ceo_settlement,
            ),
        )
        return result


class LaunchAutonomousDagRunResponse(StrictSchemaModel):
    """Autonomous DAG-run launch or idempotent replay response from Orchestration."""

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
