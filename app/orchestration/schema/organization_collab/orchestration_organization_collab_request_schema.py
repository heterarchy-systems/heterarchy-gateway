"""Strict request contracts for 2-tier Organization Collaboration routes."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.organization_collab.organization_collab_inner_dto import (
    OrganizationCollabCandidateIntentDto,
    OrganizationCollabLaunchCommandDto,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchDagRunScopedSourceSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
    require_unique_mcp_server_ids,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.types.dag_run_types import NonBlankDagRunDriverText
from app.orchestration.schema.types.organization_collab_types import (
    CollabMaxRejectionRounds,
    NonBlankCollabText,
    PositiveCollabCount,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import MAX_DAG_RUN_MCP_SERVERS
from app.shared.ingredient_element.orchestration.organization_collab_enums import (
    OrganizationCollabLimitEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("teamIds", None),
    ("ceoFullDelegation", False),
    ("maxPeerRejectionRounds", None),
    ("permissions", None),
    ("defaultWorktreePath", None),
    ("mcpServers", None),
    ("candidateIntents", None),
)


class OrganizationCollabCandidateIntentSchema(StrictSchemaModel):
    """One exact Forge-backed author, target, lease and allowed-path selection."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Existing selected Team UUID."),
    ]
    member_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="memberProfileId", description="Exact existing Team member profile UUID."),
    ]
    activity_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="activityId", description="Existing Forge activity UUID."),
    ]
    goal_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="goalId", description="Existing Forge goal UUID."),
    ]
    expected_goal_revision: Annotated[
        PositiveCollabCount,
        Field(alias="expectedGoalRevision", description="Expected positive Forge goal revision."),
    ]
    dag_revision: Annotated[
        PositiveCollabCount,
        Field(alias="dagRevision", description="Expected positive current DAG revision."),
    ]
    node_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="nodeId", description="Exact selected active DAG node UUID."),
    ]
    expected_node_revision: Annotated[
        PositiveCollabCount,
        Field(alias="expectedNodeRevision", description="Expected positive DAG node revision."),
    ]
    writer_lease_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="writerLeaseId", description="Existing Forge Writer Lease UUID."),
    ]
    expected_writer_lease_revision: Annotated[
        PositiveCollabCount,
        Field(
            alias="expectedWriterLeaseRevision",
            description="Expected positive Writer Lease revision from trusted readback.",
        ),
    ]
    expected_agent_revision: Annotated[
        PositiveCollabCount,
        Field(
            alias="expectedAgentRevision",
            description="Expected positive Forge AgentInstance revision from agent_get_context.",
        ),
    ]
    scoped_source: Annotated[
        LaunchDagRunScopedSourceSchema,
        Field(alias="scopedSource", description="Exact Forge repository and HEAD selection."),
    ]
    allowed_paths: Annotated[
        list[Annotated[NonBlankDagRunDriverText, Field(max_length=4096)]],
        Field(
            alias="allowedPaths",
            description="Exact non-overlapping Workspace-relative paths authorized by Forge.",
            min_length=1,
            max_length=int(OrganizationCollabLimitEnum.MAX_CANDIDATE_ALLOWED_PATHS),
        ),
    ]

    @field_validator("allowed_paths")
    @classmethod
    def validate_allowed_path_bytes(cls, value: list[str]) -> list[str]:
        """Keep the exact candidate path list within its UTF-8 byte budget.

        Args:
            value: Validated nonblank Workspace-relative paths.
        Return:
            Unchanged path list within the source contract's byte budget.
        """
        path_bytes = sum(len(path.encode("utf-8")) for path in value)
        if path_bytes > int(OrganizationCollabLimitEnum.MAX_CANDIDATE_ALLOWED_PATH_BYTES):
            raise ValueError("candidate allowedPaths exceeds the 64 KiB byte limit")
        result = value
        return result

    def to_inner_dto(self) -> OrganizationCollabCandidateIntentDto:
        """Convert validated candidate scope into its immutable launch DTO.

        Args:
            None.
        Return:
            Typed candidate author intent for Orchestration.
        """
        result = OrganizationCollabCandidateIntentDto(
            team_id=self.team_id,
            member_profile_id=self.member_profile_id,
            activity_id=self.activity_id,
            goal_id=self.goal_id,
            expected_goal_revision=self.expected_goal_revision,
            dag_revision=self.dag_revision,
            node_id=self.node_id,
            expected_node_revision=self.expected_node_revision,
            writer_lease_id=self.writer_lease_id,
            expected_writer_lease_revision=self.expected_writer_lease_revision,
            expected_agent_revision=self.expected_agent_revision,
            scoped_source=self.scoped_source.to_inner_dto(),
            allowed_paths=tuple(self.allowed_paths),
        )
        return result


class CandidateLaunchSafetyFilter(StrictSchemaModel):
    """Describe the exact safe launch state allowed for candidate writes."""

    explicit_team_ids: Annotated[
        bool, Field(description="At least one explicit selected Team exists.")
    ]
    unique_candidate_teams: Annotated[
        bool, Field(description="Each candidate names a distinct Team.")
    ]
    candidates_belong_to_selected_teams: Annotated[
        bool, Field(description="Every candidate Team appears in the explicit Team selection.")
    ]
    ceo_full_delegation: Annotated[
        bool, Field(description="Whether full CEO delegation is enabled.")
    ]
    default_worktree_path_present: Annotated[
        bool, Field(description="Whether a default worktree path was supplied.")
    ]
    permissions_present: Annotated[
        bool, Field(description="Whether explicit execution permissions were supplied.")
    ]
    allow_workspace_write: Annotated[
        bool, Field(description="Whether workspace writes are enabled.")
    ]
    allow_local_shell: Annotated[bool, Field(description="Whether local shell access is enabled.")]
    allow_network: Annotated[bool, Field(description="Whether network access is enabled.")]
    mcp_servers_explicitly_empty: Annotated[
        bool, Field(description="Whether the launch explicitly disables MCP servers.")
    ]
    request_within_byte_limit: Annotated[
        bool, Field(description="Whether the serialized candidate launch fits its byte limit.")
    ]


_SAFE_CANDIDATE_LAUNCH_FILTER = CandidateLaunchSafetyFilter(
    explicit_team_ids=True,
    unique_candidate_teams=True,
    candidates_belong_to_selected_teams=True,
    ceo_full_delegation=False,
    default_worktree_path_present=False,
    permissions_present=True,
    allow_workspace_write=False,
    allow_local_shell=False,
    allow_network=False,
    mcp_servers_explicitly_empty=True,
    request_within_byte_limit=True,
)


class OrganizationCollabLaunchRequest(StrictSchemaModel):
    """Launch or replay a 2-tier Organization collaboration session."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Target Workspace UUID for sandbox & MCP scope."),
    ]
    title: Annotated[
        NonBlankCollabText | None,
        Field(description="Optional nonblank collaboration session display title."),
    ]
    prompt: Annotated[
        NonBlankCollabText,
        Field(description="Nonblank goal prompt driving the 2-tier Organization collaboration."),
    ]
    team_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID] | None,
        Field(
            alias="teamIds",
            description="Optional explicit participating Team UUIDs; omit or [] for CEO autonomous selection.",
        ),
    ]
    ceo_full_delegation: Annotated[
        bool,
        Field(
            alias="ceoFullDelegation",
            description="Explicit UI switch enabling CEO arbitration within sandbox; fail-closed False by default.",
        ),
    ]
    max_peer_rejection_rounds: Annotated[
        CollabMaxRejectionRounds | None,
        Field(
            alias="maxPeerRejectionRounds",
            description="Optional peer rejection round cap (0..=4).",
        ),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Optional explicit execution permission flags."),
    ]
    default_worktree_path: Annotated[
        NonBlankCollabText | None,
        Field(
            alias="defaultWorktreePath",
            description="Optional default host workspace worktree directory path.",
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
    candidate_intents: Annotated[
        list[OrganizationCollabCandidateIntentSchema] | None,
        Field(
            alias="candidateIntents",
            description="Optional exact Forge-backed author scopes for selected Teams.",
            max_length=int(OrganizationCollabLimitEnum.MAX_CANDIDATE_INTENTS),
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional launch keys before strict validation.

        Args:
            value: Unvalidated collaboration launch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_LAUNCH_OPTIONAL_KEYS)
        return result

    @field_validator("team_ids")
    @classmethod
    def validate_unique_team_ids(cls, value: list[UUID] | None) -> list[UUID] | None:
        """Reject duplicate Team UUIDs in explicit collaboration staffing requests.

        Args:
            value: Optional list of participating Team UUIDs.
        Return:
            Unchanged validated list or None.
        """
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Organization collaboration teamIds must not contain duplicates")
        result = value
        return result

    @field_validator("mcp_servers")
    @classmethod
    def validate_mcp_servers(
        cls,
        value: list[LaunchDagRunMcpServerSchema] | None,
    ) -> list[LaunchDagRunMcpServerSchema] | None:
        """Reject duplicate serverId entries in explicit mcpServers overrides.

        Args:
            value: Optional list of declared MCP server entries.
        Return:
            Unchanged validated list or None.
        """
        result = require_unique_mcp_server_ids(servers=value)
        return result

    @model_validator(mode="after")
    def validate_candidate_launch(self) -> Self:
        """Require explicit team, lease, source and least-privilege fields for candidate writes.

        Args:
            None.
        Return:
            Validated collaboration request.
        """
        intents = self.candidate_intents
        if not intents:
            return self
        intent_team_ids = [intent.team_id for intent in intents]
        team_ids = self.team_ids or []
        permissions = self.permissions
        request_bytes = len(self.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
        observed = CandidateLaunchSafetyFilter(
            explicit_team_ids=bool(team_ids),
            unique_candidate_teams=len(set(intent_team_ids)) == len(intent_team_ids),
            candidates_belong_to_selected_teams=set(intent_team_ids).issubset(set(team_ids)),
            ceo_full_delegation=self.ceo_full_delegation,
            default_worktree_path_present=self.default_worktree_path is not None,
            permissions_present=permissions is not None,
            allow_workspace_write=(
                permissions.allow_workspace_write if permissions is not None else False
            ),
            allow_local_shell=permissions.allow_local_shell if permissions is not None else False,
            allow_network=permissions.allow_network if permissions is not None else False,
            mcp_servers_explicitly_empty=self.mcp_servers == [],
            request_within_byte_limit=request_bytes
            <= int(OrganizationCollabLimitEnum.MAX_CANDIDATE_LAUNCH_REQUEST_BYTES),
        )
        if observed != _SAFE_CANDIDATE_LAUNCH_FILTER:
            failure_message = (
                "candidate launch request exceeds the 128 KiB byte limit"
                if not observed.request_within_byte_limit
                else "candidateIntents require unique selected teams, an explicit least-privilege sandbox, empty mcpServers and no defaultWorktreePath"
            )
            raise ValueError(failure_message)
        return self

    def to_inner_dto(self) -> OrganizationCollabLaunchCommandDto:
        """Convert the validated launch request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable collaboration launch command DTO.
        """
        result = OrganizationCollabLaunchCommandDto(
            request_id=self.request_id,
            workspace_id=self.workspace_id,
            title=self.title,
            prompt=self.prompt,
            team_ids=tuple(self.team_ids) if self.team_ids is not None else None,
            ceo_full_delegation=self.ceo_full_delegation,
            max_peer_rejection_rounds=self.max_peer_rejection_rounds,
            permissions=(self.permissions.to_inner_dto() if self.permissions is not None else None),
            default_worktree_path=self.default_worktree_path,
            mcp_servers=(
                tuple(server.to_inner_dto() for server in self.mcp_servers)
                if self.mcp_servers is not None
                else None
            ),
            candidate_intents=(
                tuple(intent.to_inner_dto() for intent in self.candidate_intents)
                if self.candidate_intents is not None
                else None
            ),
        )
        return result
