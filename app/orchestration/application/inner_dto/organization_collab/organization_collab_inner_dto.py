"""Immutable command and projection DTOs for 2-tier Organization Collaborations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.dag_run.dag_run_driver_inner_dto import (
    LaunchDagRunMcpServerDto,
    LaunchDagRunScopedSourceDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPermissionsDto,
)
from app.orchestration.application.inner_dto.types.organization_collab.organization_collab_types import (
    DeleteOrganizationCollabResponseDict,
    OrganizationCollabCandidateIntentDict,
    OrganizationCollabDelegatedReceiptDict,
    OrganizationCollabInspectionResponseDict,
    OrganizationCollabLaunchRequestDict,
    OrganizationCollabListResponseDict,
    OrganizationCollabPacketDict,
    OrganizationCollabSessionDict,
    OrganizationCollabTeamRunDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_collab_types import (
    NonNegativeCollabCount,
    PositiveCollabCount,
)
from app.shared.filter_module.orchestration_filter import LaunchOrganizationCollabOptionalFilter
from app.shared.ingredient_element.orchestration.organization_collab_enums import (
    OrganizationCollabDelegationTriggerEnum,
    OrganizationCollabPacketKindEnum,
    OrganizationCollabSelectionModeEnum,
    OrganizationCollabStateEnum,
    OrganizationCollabTeamRunStateEnum,
    OrganizationCollabUnitKindEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import validate_json_object

_LAUNCH_COLLAB_REQUEST_ADAPTER = TypeAdapter(OrganizationCollabLaunchRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabCandidateIntentDto:
    """Immutable exact author, Forge target, lease and path scope for one selected Team."""

    team_id: UUID
    member_profile_id: UUID
    activity_id: UUID
    goal_id: UUID
    expected_goal_revision: PositiveCollabCount
    dag_revision: PositiveCollabCount
    node_id: UUID
    expected_node_revision: PositiveCollabCount
    writer_lease_id: UUID
    expected_writer_lease_revision: PositiveCollabCount
    expected_agent_revision: PositiveCollabCount
    scoped_source: LaunchDagRunScopedSourceDto
    allowed_paths: tuple[str, ...]

    def to_dict(self) -> OrganizationCollabCandidateIntentDict:
        """Serialize the exact candidate-author wire fields.

        Args:
            None.
        Return:
            Closed camelCase candidate intent dictionary.
        """
        result = OrganizationCollabCandidateIntentDict(
            teamId=str(self.team_id),
            memberProfileId=str(self.member_profile_id),
            activityId=str(self.activity_id),
            goalId=str(self.goal_id),
            expectedGoalRevision=self.expected_goal_revision,
            dagRevision=self.dag_revision,
            nodeId=str(self.node_id),
            expectedNodeRevision=self.expected_node_revision,
            writerLeaseId=str(self.writer_lease_id),
            expectedWriterLeaseRevision=self.expected_writer_lease_revision,
            expectedAgentRevision=self.expected_agent_revision,
            scopedSource=self.scoped_source.to_dict(),
            allowedPaths=list(self.allowed_paths),
        )
        return result


def _optional_uuid(value: UUID | None) -> str | None:
    """Convert an optional UUID to canonical string form or None.

    Args:
        value: Optional UUID instance.
    Return:
        Canonical string representation or None.
    """
    result = str(value) if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabLaunchCommandDto:
    """Immutable command for launching or replaying a 2-tier Organization collaboration."""

    request_id: UUID
    workspace_id: UUID
    title: str | None
    prompt: str
    team_ids: tuple[UUID, ...] | None
    ceo_full_delegation: bool
    max_peer_rejection_rounds: int | None
    permissions: ExecutionPermissionsDto | None
    default_worktree_path: str | None
    mcp_servers: tuple[LaunchDagRunMcpServerDto, ...] | None
    candidate_intents: tuple[OrganizationCollabCandidateIntentDto, ...] | None

    def to_dict(self) -> OrganizationCollabLaunchRequestDict:
        """Serialize the launch command omitting unset optional wire keys.

        Args:
            None.
        Return:
            Complete camelCase collaboration launch request dictionary.
        """
        base = OrganizationCollabLaunchRequestDict(
            requestId=str(self.request_id),
            workspaceId=str(self.workspace_id),
            prompt=self.prompt,
            ceoFullDelegation=self.ceo_full_delegation,
        )
        permissions_payload: JsonObject | None = (
            validate_json_object(value=self.permissions.to_dict())
            if self.permissions is not None
            else None
        )
        mcp_server_payloads: list[JsonObject] | None
        if self.mcp_servers:
            mcp_server_payloads = [
                validate_json_object(value=server.to_dict()) for server in self.mcp_servers
            ]
        elif self.candidate_intents:
            mcp_server_payloads = []
        else:
            mcp_server_payloads = None
        candidate_intent_payloads: list[JsonObject] | None = (
            [validate_json_object(value=intent.to_dict()) for intent in self.candidate_intents]
            if self.candidate_intents is not None
            else None
        )
        optional_fields = LaunchOrganizationCollabOptionalFilter(
            title=self.title,
            team_ids=(
                [str(team_id) for team_id in self.team_ids] if self.team_ids is not None else None
            ),
            max_peer_rejection_rounds=self.max_peer_rejection_rounds,
            permissions=permissions_payload,
            default_worktree_path=self.default_worktree_path,
            mcp_servers=mcp_server_payloads,
            candidate_intents=candidate_intent_payloads,
        ).to_body()
        result = _LAUNCH_COLLAB_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabSessionDto:
    """Immutable 2-tier Organization collaboration session snapshot."""

    collab_session_id: UUID
    organization_id: UUID
    workspace_id: UUID
    request_id: UUID
    title: str
    prompt: str
    state: OrganizationCollabStateEnum
    selection_mode: OrganizationCollabSelectionModeEnum
    selected_team_ids: tuple[UUID, ...]
    ceo_full_delegation: bool
    max_peer_rejection_rounds: NonNegativeCollabCount
    peer_rejection_count: NonNegativeCollabCount
    human_review_reason: str | None
    owner_inbox_item_id: UUID | None
    created_at_ms: TimestampMs
    updated_at_ms: TimestampMs

    def to_dict(self) -> OrganizationCollabSessionDict:
        """Serialize the collaboration session using camelCase wire names.

        Args:
            None.
        Return:
            Complete camelCase collaboration session dictionary.
        """
        result = OrganizationCollabSessionDict(
            collabSessionId=str(self.collab_session_id),
            organizationId=str(self.organization_id),
            workspaceId=str(self.workspace_id),
            requestId=str(self.request_id),
            title=self.title,
            prompt=self.prompt,
            state=self.state.value,
            selectionMode=self.selection_mode.value,
            selectedTeamIds=[str(team_id) for team_id in self.selected_team_ids],
            ceoFullDelegation=self.ceo_full_delegation,
            maxPeerRejectionRounds=self.max_peer_rejection_rounds,
            peerRejectionCount=self.peer_rejection_count,
            humanReviewReason=self.human_review_reason,
            ownerInboxItemId=_optional_uuid(value=self.owner_inbox_item_id),
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabTeamRunDto:
    """Immutable child team DAG-run binding inside a collaboration session."""

    team_run_ordinal: PositiveCollabCount
    team_id: UUID
    team_name: str
    dag_run_id: UUID
    attempt_round: NonNegativeCollabCount
    run_state: OrganizationCollabTeamRunStateEnum
    worktree_ref: str | None
    promoted_commit_oid: str | None
    started_at_ms: TimestampMs
    settled_at_ms: TimestampMs | None

    def to_dict(self) -> OrganizationCollabTeamRunDict:
        """Serialize the child team run record using camelCase wire names.

        Args:
            None.
        Return:
            Complete camelCase collaboration team run dictionary.
        """
        result = OrganizationCollabTeamRunDict(
            teamRunOrdinal=self.team_run_ordinal,
            teamId=str(self.team_id),
            teamName=self.team_name,
            dagRunId=str(self.dag_run_id),
            attemptRound=self.attempt_round,
            runState=self.run_state.value,
            worktreeRef=self.worktree_ref,
            promotedCommitOid=self.promoted_commit_oid,
            startedAtMs=self.started_at_ms,
            settledAtMs=self.settled_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabPacketDto:
    """Immutable official external packet recorded in a collaboration session."""

    packet_id: UUID
    collab_session_id: UUID
    seq: NonNegativeCollabCount
    packet_kind: OrganizationCollabPacketKindEnum
    source_dag_run_id: UUID | None
    from_unit_kind: OrganizationCollabUnitKindEnum
    from_team_id: UUID | None
    from_display_name: str
    to_unit_kind: OrganizationCollabUnitKindEnum
    to_team_id: UUID | None
    to_display_name: str
    summary: str
    body_markdown: str
    decision_request: str | None
    risk_and_status: str | None
    acceptance_criteria: tuple[str, ...]
    worktree_snapshot_oid: str | None
    created_at_ms: TimestampMs

    def to_dict(self) -> OrganizationCollabPacketDict:
        """Serialize the collaboration packet using camelCase wire names.

        Args:
            None.
        Return:
            Complete camelCase collaboration packet dictionary.
        """
        result = OrganizationCollabPacketDict(
            packetId=str(self.packet_id),
            collabSessionId=str(self.collab_session_id),
            seq=self.seq,
            packetKind=self.packet_kind.value,
            sourceDagRunId=_optional_uuid(value=self.source_dag_run_id),
            fromUnitKind=self.from_unit_kind.value,
            fromTeamId=_optional_uuid(value=self.from_team_id),
            fromDisplayName=self.from_display_name,
            toUnitKind=self.to_unit_kind.value,
            toTeamId=_optional_uuid(value=self.to_team_id),
            toDisplayName=self.to_display_name,
            summary=self.summary,
            bodyMarkdown=self.body_markdown,
            decisionRequest=self.decision_request,
            riskAndStatus=self.risk_and_status,
            acceptanceCriteria=list(self.acceptance_criteria),
            worktreeSnapshotOid=self.worktree_snapshot_oid,
            createdAtMs=self.created_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabDelegatedReceiptDto:
    """Immutable CEO full-delegation arbitration or sign-off receipt."""

    receipt_id: UUID
    collab_session_id: UUID
    seq: NonNegativeCollabCount
    trigger_reason: OrganizationCollabDelegationTriggerEnum
    decision_summary: str
    rationale_markdown: str
    within_workspace_sandbox: bool
    recorded_at_ms: TimestampMs

    def to_dict(self) -> OrganizationCollabDelegatedReceiptDict:
        """Serialize the delegated decision receipt using camelCase wire names.

        Args:
            None.
        Return:
            Complete camelCase delegated receipt dictionary.
        """
        result = OrganizationCollabDelegatedReceiptDict(
            receiptId=str(self.receipt_id),
            collabSessionId=str(self.collab_session_id),
            seq=self.seq,
            triggerReason=self.trigger_reason.value,
            decisionSummary=self.decision_summary,
            rationaleMarkdown=self.rationale_markdown,
            withinWorkspaceSandbox=self.within_workspace_sandbox,
            recordedAtMs=self.recorded_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabListResponseDto:
    """Immutable list response wrapping bounded collaboration session summaries."""

    sessions: tuple[OrganizationCollabSessionDto, ...]

    def to_dict(self) -> OrganizationCollabListResponseDict:
        """Serialize the collaboration session list response.

        Args:
            None.
        Return:
            Complete camelCase collaboration list response dictionary.
        """
        result = OrganizationCollabListResponseDict(
            sessions=[session.to_dict() for session in self.sessions],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationCollabInspectionResponseDto:
    """Immutable full collaboration session inspection response."""

    session: OrganizationCollabSessionDto
    team_runs: tuple[OrganizationCollabTeamRunDto, ...]
    packets: tuple[OrganizationCollabPacketDto, ...]
    delegated_receipts: tuple[OrganizationCollabDelegatedReceiptDto, ...]

    def to_dict(self) -> OrganizationCollabInspectionResponseDict:
        """Serialize the full collaboration inspection response.

        Args:
            None.
        Return:
            Complete camelCase collaboration inspection response dictionary.
        """
        result = OrganizationCollabInspectionResponseDict(
            session=self.session.to_dict(),
            teamRuns=[team_run.to_dict() for team_run in self.team_runs],
            packets=[packet.to_dict() for packet in self.packets],
            delegatedReceipts=[receipt.to_dict() for receipt in self.delegated_receipts],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DeleteOrganizationCollabResponseDto:
    """Immutable 2-tier Organization collaboration hard-delete receipt."""

    organization_id: UUID
    collab_session_id: UUID
    deleted: bool
    deleted_dag_run_ids: tuple[UUID, ...]

    def to_dict(self) -> DeleteOrganizationCollabResponseDict:
        """Serialize the collaboration hard-delete receipt in camelCase wire form.

        Args:
            None.
        Return:
            Complete camelCase collaboration hard-delete receipt dictionary.
        """
        result = DeleteOrganizationCollabResponseDict(
            organizationId=str(self.organization_id),
            collabSessionId=str(self.collab_session_id),
            deleted=self.deleted,
            deletedDagRunIds=[str(item) for item in self.deleted_dag_run_ids],
        )
        return result
