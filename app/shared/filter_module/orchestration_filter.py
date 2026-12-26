"""Shared query and optional-body filter schemas for Orchestration."""

from typing import Annotated

from pydantic import ConfigDict, Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunConvergenceTargetEnum,
    DagRunExecutionStyleEnum,
    DagRunTaskLaneEnum,
    DagSettlementModeEnum,
    SeatCriticalityEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.organization_collab_enums import (
    OrganizationCollabLimitEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import (
    UInt32,
    UInt64,
    WireUUID,
)

_MAX_PROFILE_LIST_LIMIT = 64
MAX_DAG_RUN_LIST_SIZE = 128
MAX_DAG_RUN_EVENTS_PAGE_SIZE = 128
MAX_ORG_COLLAB_LIST_SIZE = int(OrganizationCollabLimitEnum.MAX_LIST_LIMIT)


class ProfileListFilter(BaseFilter):
    """Optional bounded query for the Agent Profile catalogue."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional result limit from 1 through 64.",
            ge=1,
            le=_MAX_PROFILE_LIST_LIMIT,
        ),
    ] = None


class DagRunListFilter(BaseFilter):
    """Optional bounded DAG-run list query."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional result count from 1 through 128.",
            ge=1,
            le=MAX_DAG_RUN_LIST_SIZE,
        ),
    ] = None


class DagRunEventsFilter(BaseFilter):
    """Optional query filter for bounded incremental DAG-run structured event reads."""

    after_seq: Annotated[
        UInt64 | None,
        Field(
            description="Return events strictly after this monotonic sequence.",
            alias="afterSeq",
        ),
    ] = None
    limit: Annotated[
        int | None,
        Field(
            description="Maximum page size from one through 128.",
            ge=1,
            le=MAX_DAG_RUN_EVENTS_PAGE_SIZE,
        ),
    ] = None


class CreateDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run creation."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    scope: Annotated[
        JsonObject | None,
        Field(description="Optional Workspace scope snapshot."),
    ] = None
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(alias="staffingPolicy", description="Optional canonical staffing policy kind."),
    ] = None


class ForgeCreateDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Forge-backed DAG-run creation."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(alias="staffingPolicy", description="Optional canonical staffing policy kind."),
    ] = None


class PostDagRunEventOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run event posts."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    author_member_id: Annotated[
        WireUUID | None,
        Field(alias="authorMemberId", description="Optional author member UUID."),
    ] = None


class AddDagRunMemberOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for adding a DAG-run member."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    parent_member_id: Annotated[
        WireUUID | None,
        Field(alias="parentMemberId", description="Optional parent member UUID."),
    ] = None
    worktree_path: Annotated[
        str | None,
        Field(alias="worktreePath", description="Optional explicit member worktree path."),
    ] = None


class RecordDagRunVerdictOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run verdict recording."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    panel_id: Annotated[
        WireUUID | None,
        Field(alias="panelId", description="Optional verification panel UUID."),
    ] = None


class ConvergeDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run convergence."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    target_state: Annotated[
        DagRunConvergenceTargetEnum | None,
        Field(alias="targetState", description="Optional explicit convergence target state."),
    ] = None


class ForgeSettleDagRunOutboxOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Forge DAG-run outbox settlement."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    migration_id: Annotated[
        WireUUID | None,
        Field(alias="outboxMigrationId", description="Optional outbox migration UUID."),
    ] = None
    after_sequence: Annotated[
        UInt64 | None,
        Field(alias="outboxAfterSequence", description="Optional exclusive outbox sequence."),
    ] = None


class LaunchDagRunAgentSlotOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run launch agent slots."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    objective: Annotated[
        str | None,
        Field(description="Optional role-specific objective override."),
    ] = None
    persona_skill_id: Annotated[
        str | None,
        Field(alias="personaSkillId", description="Optional bound Mission Persona skill ID."),
    ] = None
    write_files: Annotated[
        list[str] | None,
        Field(alias="writeFiles", description="Optional declared worker write paths."),
    ] = None
    seat_criticality: Annotated[
        SeatCriticalityEnum | None,
        Field(
            alias="seatCriticality",
            description="Optional explicit authority/criticality tier for this agent slot.",
        ),
    ] = None


class LaunchDagRunMcpServerOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run MCP servers."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    command: Annotated[
        str | None,
        Field(description="Optional stdio executable path."),
    ] = None
    args: Annotated[
        list[str] | None,
        Field(description="Optional non-empty stdio argument list."),
    ] = None
    url: Annotated[
        str | None,
        Field(description="Optional Streamable HTTP endpoint URL."),
    ] = None
    has_read_pin: Annotated[
        bool | None,
        Field(
            alias="hasReadPin",
            description="Optional true marker when bridged server has >=1 READ pin.",
        ),
    ] = None


class LaunchDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run launch."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    title: Annotated[
        str | None,
        Field(description="Optional display title for the launched DAG run."),
    ] = None
    execution_style: Annotated[
        DagRunExecutionStyleEnum | None,
        Field(alias="executionStyle", description="Optional autonomous execution style."),
    ] = None
    execution_plan: Annotated[
        ExecutionPlanKindEnum | None,
        Field(
            alias="executionPlan",
            description="Optional canonical execution plan kind (GRAPH).",
        ),
    ] = None
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(
            alias="staffingPolicy",
            description="Optional canonical staffing policy kind (AUTO or MANUAL).",
        ),
    ] = None
    agent_slots: Annotated[
        list[JsonObject] | None,
        Field(alias="agentSlots", description="Optional explicit roster slot specifications."),
    ] = None
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(alias="approvalMode", description="Optional CLI approval mode."),
    ] = None
    permissions: Annotated[
        JsonObject | None,
        Field(description="Optional explicit execution permission flags."),
    ] = None
    scope: Annotated[
        JsonObject | None,
        Field(description="Optional Workspace scope proof."),
    ] = None
    scoped_source: Annotated[
        JsonObject | None,
        Field(alias="scopedSource", description="Optional explicit Forge-scoped source input."),
    ] = None
    forge_session_id: Annotated[
        WireUUID | None,
        Field(alias="forgeSessionId", description="Optional Forge session UUID."),
    ] = None
    participant_id: Annotated[
        WireUUID | None,
        Field(alias="participantId", description="Optional Workspace participant UUID."),
    ] = None
    start_from_wave_index: Annotated[
        UInt32 | None,
        Field(alias="startFromWaveIndex", description="Optional staged wave resume index."),
    ] = None
    prior_wave_context: Annotated[
        str | None,
        Field(alias="priorWaveContext", description="Optional prior wave synthesis context."),
    ] = None
    reused_roster_names: Annotated[
        list[str] | None,
        Field(alias="reusedRosterNames", description="Optional reused prior wave roster names."),
    ] = None
    team_id: Annotated[
        WireUUID | None,
        Field(alias="teamId", description="Optional Organization Team UUID."),
    ] = None
    organization_id: Annotated[
        WireUUID | None,
        Field(alias="organizationId", description="Optional native Organization UUID."),
    ] = None
    acceptance_criteria: Annotated[
        list[JsonObject] | None,
        Field(
            alias="acceptanceCriteria",
            description="Optional declared acceptance criteria evaluated by Orchestration.",
        ),
    ] = None
    capture_baseline: Annotated[
        bool | None,
        Field(alias="captureBaseline", description="Optional baseline capture request flag."),
    ] = None
    task_lane: Annotated[
        DagRunTaskLaneEnum | None,
        Field(alias="taskLane", description="Optional task-lane routing hint."),
    ] = None
    mcp_servers: Annotated[
        list[JsonObject] | None,
        Field(
            alias="mcpServers",
            description="Optional workspace-scoped MCP server definitions forwarded to Orchestration.",
        ),
    ] = None
    settlement_mode: Annotated[
        DagSettlementModeEnum | None,
        Field(
            alias="settlementMode",
            description="Optional settlement lane override (forge commit vs structured receipt).",
        ),
    ] = None
    ceo_full_delegation: Annotated[
        bool | None,
        Field(
            alias="ceoFullDelegation",
            description="Whether the CEO delegated bounded degraded settlement authority.",
        ),
    ] = None
    allow_degraded_ceo_settlement: Annotated[
        bool | None,
        Field(
            alias="allowDegradedCeoSettlement",
            description="Whether eligible partial-roster degraded settlement is permitted.",
        ),
    ] = None


class LaunchDagRunScopedRepositoryOptionalFilter(BaseFilter):
    """Optional untracked source paths omitted when the repository declares none."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    untracked_paths: Annotated[
        list[str] | None,
        Field(alias="untrackedPaths", description="Explicit untracked source file paths."),
    ] = None


class PauseDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run pause."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    request_id: Annotated[
        WireUUID | None,
        Field(alias="requestId", description="Optional non-nil pause request UUID."),
    ] = None


class ResumeDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run resume."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(alias="approvalMode", description="Optional CLI approval mode."),
    ] = None
    permissions: Annotated[
        JsonObject | None,
        Field(description="Optional explicit execution permission flags."),
    ] = None
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    forge_session_id: Annotated[
        WireUUID | None,
        Field(alias="forgeSessionId", description="Optional Forge session UUID."),
    ] = None


class OrganizationCollabListFilter(BaseFilter):
    """Optional bounded query filter for listing Organization collaboration sessions."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional result count from 1 through 128.",
            ge=1,
            le=MAX_ORG_COLLAB_LIST_SIZE,
        ),
    ] = None


class LaunchOrganizationCollabOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for 2-tier Organization collab launch."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    title: Annotated[
        str | None,
        Field(description="Optional display title for the collaboration session."),
    ] = None
    team_ids: Annotated[
        list[str] | None,
        Field(alias="teamIds", description="Optional explicit participating Team UUIDs."),
    ] = None
    max_peer_rejection_rounds: Annotated[
        int | None,
        Field(
            alias="maxPeerRejectionRounds",
            description="Optional peer rejection round budget (0..=4).",
        ),
    ] = None
    permissions: Annotated[
        JsonObject | None,
        Field(description="Optional explicit execution permission flags."),
    ] = None
    default_worktree_path: Annotated[
        str | None,
        Field(
            alias="defaultWorktreePath",
            description="Optional default workspace worktree path.",
        ),
    ] = None
    mcp_servers: Annotated[
        list[JsonObject] | None,
        Field(
            alias="mcpServers",
            description="Optional workspace-scoped R2 MCP server definitions.",
        ),
    ] = None
    candidate_intents: Annotated[
        list[JsonObject] | None,
        Field(
            alias="candidateIntents",
            description="Optional exact Forge-backed author scopes for selected Teams.",
        ),
    ] = None
