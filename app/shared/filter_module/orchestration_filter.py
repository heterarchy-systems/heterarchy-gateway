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
        Field(description="Workspace scope snapshot; required, null leaves it out of the request."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description=(
                "Excluded model identifiers; required, null leaves it out of the request."
            ),
        ),
    ]
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(
            alias="staffingPolicy",
            description=(
                "Canonical staffing policy kind; required, null leaves it out of the request."
            ),
        ),
    ]


class ForgeCreateDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Forge-backed DAG-run creation."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description=(
                "Excluded model identifiers; required, null leaves it out of the request."
            ),
        ),
    ]
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(
            alias="staffingPolicy",
            description=(
                "Canonical staffing policy kind; required, null leaves it out of the request."
            ),
        ),
    ]


class PostDagRunEventOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run event posts."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    author_member_id: Annotated[
        WireUUID | None,
        Field(
            alias="authorMemberId",
            description="Author member UUID; required, null leaves it out of the request.",
        ),
    ]


class AddDagRunMemberOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for adding a DAG-run member."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    parent_member_id: Annotated[
        WireUUID | None,
        Field(
            alias="parentMemberId",
            description="Parent member UUID; required, null leaves it out of the request.",
        ),
    ]
    worktree_path: Annotated[
        str | None,
        Field(
            alias="worktreePath",
            description=(
                "Explicit member worktree path; required, null leaves it out of the request."
            ),
        ),
    ]


class RecordDagRunVerdictOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run verdict recording."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    panel_id: Annotated[
        WireUUID | None,
        Field(
            alias="panelId",
            description="Verification panel UUID; required, null leaves it out of the request.",
        ),
    ]


class ConvergeDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run convergence."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    target_state: Annotated[
        DagRunConvergenceTargetEnum | None,
        Field(
            alias="targetState",
            description=(
                "Explicit convergence target state; required, null leaves it out of the request."
            ),
        ),
    ]


class ForgeSettleDagRunOutboxOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Forge DAG-run outbox settlement."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    migration_id: Annotated[
        WireUUID | None,
        Field(
            alias="outboxMigrationId",
            description="Outbox migration UUID; required, null leaves it out of the request.",
        ),
    ]
    after_sequence: Annotated[
        UInt64 | None,
        Field(
            alias="outboxAfterSequence",
            description=("Exclusive outbox sequence; required, null leaves it out of the request."),
        ),
    ]


class LaunchDagRunAgentSlotOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run launch agent slots."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    objective: Annotated[
        str | None,
        Field(
            description=(
                "Role-specific objective override; required, null leaves it out of the request."
            )
        ),
    ]
    persona_skill_id: Annotated[
        str | None,
        Field(
            alias="personaSkillId",
            description=(
                "Bound Mission Persona skill ID; required, null leaves it out of the request."
            ),
        ),
    ]
    write_files: Annotated[
        list[str] | None,
        Field(
            alias="writeFiles",
            description=(
                "Declared worker write paths; required, null leaves it out of the request."
            ),
        ),
    ]
    seat_criticality: Annotated[
        SeatCriticalityEnum | None,
        Field(
            alias="seatCriticality",
            description=(
                "Explicit authority/criticality tier for this agent slot; required, "
                "null leaves it out of the request."
            ),
        ),
    ]


class LaunchDagRunMcpServerOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for DAG-run MCP servers."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    command: Annotated[
        str | None,
        Field(description="Stdio executable path; required, null leaves it out of the request."),
    ]
    args: Annotated[
        list[str] | None,
        Field(
            description=(
                "Non-empty stdio argument list; required, null leaves it out of the request."
            )
        ),
    ]
    url: Annotated[
        str | None,
        Field(
            description=(
                "Streamable HTTP endpoint URL; required, null leaves it out of the request."
            )
        ),
    ]
    has_read_pin: Annotated[
        bool | None,
        Field(
            alias="hasReadPin",
            description=(
                "True marker when bridged server has >=1 READ pin; required, null "
                "leaves it out of the request."
            ),
        ),
    ]


class LaunchDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run launch."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    title: Annotated[
        str | None,
        Field(
            description=(
                "Display title for the launched DAG run; required, null leaves it out "
                "of the request."
            )
        ),
    ]
    execution_style: Annotated[
        DagRunExecutionStyleEnum | None,
        Field(
            alias="executionStyle",
            description=(
                "Autonomous execution style; required, null leaves it out of the request."
            ),
        ),
    ]
    execution_plan: Annotated[
        ExecutionPlanKindEnum | None,
        Field(
            alias="executionPlan",
            description=(
                "Canonical execution plan kind (GRAPH); required, null leaves it out of"
                " the request."
            ),
        ),
    ]
    staffing_policy: Annotated[
        StaffingPolicyKindEnum | None,
        Field(
            alias="staffingPolicy",
            description=(
                "Canonical staffing policy kind (AUTO or MANUAL); required, null leaves"
                " it out of the request."
            ),
        ),
    ]
    agent_slots: Annotated[
        list[JsonObject] | None,
        Field(
            alias="agentSlots",
            description=(
                "Explicit roster slot specifications; required, null leaves it out of the request."
            ),
        ),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description=(
                "Excluded model identifiers; required, null leaves it out of the request."
            ),
        ),
    ]
    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(
            alias="approvalMode",
            description="CLI approval mode; required, null leaves it out of the request.",
        ),
    ]
    permissions: Annotated[
        JsonObject | None,
        Field(
            description=(
                "Explicit execution permission flags; required, null leaves it out of the request."
            )
        ),
    ]
    scope: Annotated[
        JsonObject | None,
        Field(description="Workspace scope proof; required, null leaves it out of the request."),
    ]
    scoped_source: Annotated[
        JsonObject | None,
        Field(
            alias="scopedSource",
            description=(
                "Explicit Forge-scoped source input; required, null leaves it out of the request."
            ),
        ),
    ]
    forge_session_id: Annotated[
        WireUUID | None,
        Field(
            alias="forgeSessionId",
            description="Forge session UUID; required, null leaves it out of the request.",
        ),
    ]
    participant_id: Annotated[
        WireUUID | None,
        Field(
            alias="participantId",
            description=(
                "Workspace participant UUID; required, null leaves it out of the request."
            ),
        ),
    ]
    start_from_wave_index: Annotated[
        UInt32 | None,
        Field(
            alias="startFromWaveIndex",
            description="Staged wave resume index; required, null leaves it out of the request.",
        ),
    ]
    prior_wave_context: Annotated[
        str | None,
        Field(
            alias="priorWaveContext",
            description=(
                "Prior wave synthesis context; required, null leaves it out of the request."
            ),
        ),
    ]
    reused_roster_names: Annotated[
        list[str] | None,
        Field(
            alias="reusedRosterNames",
            description=(
                "Reused prior wave roster names; required, null leaves it out of the request."
            ),
        ),
    ]
    team_id: Annotated[
        WireUUID | None,
        Field(
            alias="teamId",
            description="Organization Team UUID; required, null leaves it out of the request.",
        ),
    ]
    organization_id: Annotated[
        WireUUID | None,
        Field(
            alias="organizationId",
            description="Native Organization UUID; required, null leaves it out of the request.",
        ),
    ]
    acceptance_criteria: Annotated[
        list[JsonObject] | None,
        Field(
            alias="acceptanceCriteria",
            description=(
                "Declared acceptance criteria evaluated by Orchestration; required, "
                "null leaves it out of the request."
            ),
        ),
    ]
    capture_baseline: Annotated[
        bool | None,
        Field(
            alias="captureBaseline",
            description=(
                "Baseline capture request flag; required, null leaves it out of the request."
            ),
        ),
    ]
    task_lane: Annotated[
        DagRunTaskLaneEnum | None,
        Field(
            alias="taskLane",
            description="Task-lane routing hint; required, null leaves it out of the request.",
        ),
    ]
    mcp_servers: Annotated[
        list[JsonObject] | None,
        Field(
            alias="mcpServers",
            description=(
                "Workspace-scoped MCP server definitions forwarded to Orchestration; "
                "required, null leaves it out of the request."
            ),
        ),
    ]
    settlement_mode: Annotated[
        DagSettlementModeEnum | None,
        Field(
            alias="settlementMode",
            description=(
                "Settlement lane override (forge commit vs structured receipt); "
                "required, null leaves it out of the request."
            ),
        ),
    ]
    ceo_full_delegation: Annotated[
        bool | None,
        Field(
            alias="ceoFullDelegation",
            description=(
                "Whether the CEO delegated bounded degraded settlement authority; "
                "required, null leaves it out of the request."
            ),
        ),
    ]
    allow_degraded_ceo_settlement: Annotated[
        bool | None,
        Field(
            alias="allowDegradedCeoSettlement",
            description=(
                "Whether eligible partial-roster degraded settlement is permitted; "
                "required, null leaves it out of the request."
            ),
        ),
    ]


class LaunchDagRunScopedRepositoryOptionalFilter(BaseFilter):
    """Optional untracked source paths omitted when the repository declares none."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    untracked_paths: Annotated[
        list[str] | None,
        Field(
            alias="untrackedPaths",
            description=(
                "Explicit untracked source file paths; required, null leaves it out of the request."
            ),
        ),
    ]


class PauseDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run pause."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    request_id: Annotated[
        WireUUID | None,
        Field(
            alias="requestId",
            description=(
                "Non-nil pause request UUID; required, null leaves it out of the request."
            ),
        ),
    ]


class ResumeDagRunOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous DAG-run resume."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(
            alias="approvalMode",
            description="CLI approval mode; required, null leaves it out of the request.",
        ),
    ]
    permissions: Annotated[
        JsonObject | None,
        Field(
            description=(
                "Explicit execution permission flags; required, null leaves it out of the request."
            )
        ),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description=(
                "Excluded model identifiers; required, null leaves it out of the request."
            ),
        ),
    ]
    forge_session_id: Annotated[
        WireUUID | None,
        Field(
            alias="forgeSessionId",
            description="Forge session UUID; required, null leaves it out of the request.",
        ),
    ]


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
        Field(
            description=(
                "Display title for the collaboration session; required, null leaves it "
                "out of the request."
            )
        ),
    ]
    team_ids: Annotated[
        list[str] | None,
        Field(
            alias="teamIds",
            description=(
                "Explicit participating Team UUIDs; required, null leaves it out of the request."
            ),
        ),
    ]
    max_peer_rejection_rounds: Annotated[
        int | None,
        Field(
            alias="maxPeerRejectionRounds",
            description=(
                "Peer rejection round budget (0..=4); required, null leaves it out of the request."
            ),
        ),
    ]
    permissions: Annotated[
        JsonObject | None,
        Field(
            description=(
                "Explicit execution permission flags; required, null leaves it out of the request."
            )
        ),
    ]
    default_worktree_path: Annotated[
        str | None,
        Field(
            alias="defaultWorktreePath",
            description=(
                "Default workspace worktree path; required, null leaves it out of the request."
            ),
        ),
    ]
    mcp_servers: Annotated[
        list[JsonObject] | None,
        Field(
            alias="mcpServers",
            description=(
                "Workspace-scoped R2 MCP server definitions; required, null leaves it "
                "out of the request."
            ),
        ),
    ]
    candidate_intents: Annotated[
        list[JsonObject] | None,
        Field(
            alias="candidateIntents",
            description=(
                "Exact Forge-backed author scopes for selected Teams; required, null "
                "leaves it out of the request."
            ),
        ),
    ]
