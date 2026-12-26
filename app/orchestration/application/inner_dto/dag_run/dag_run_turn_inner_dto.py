"""Immutable request and result DTOs for Orchestration DAG-run member turns."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.autonomy.autonomy_snapshot_inner_dto import (
    LaunchLedgerRecordDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunEventDto,
    DagRunMemberDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPermissionsDto,
    ExecutionPreferenceDto,
    ExecutionTimeoutsDto,
    McpGrantDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_turn_types import (
    CommittedExecutionSnapshotDict,
    DagRunClaimedTurnBatchDict,
    DagRunModelSwitchResponseDict,
    DispatchDagRunTurnRequestDict,
    DispatchDagRunTurnResponseDict,
    DispatchedTurnDispositionDict,
    DispatchedTurnSupervisionDict,
    ModelAutoFailoverReceiptDict,
    SwitchDagRunMemberModelRequestDict,
)
from app.orchestration.schema.types.autonomy_types import (
    DagRevision,
    PositiveInt64,
    SignedInt32,
    UnixTimestampMs,
    WorkAttempt,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchDagRunTurnCommandDto:
    """Immutable source request for one bounded DAG-run dispatch."""

    snapshot_request_id: UUID
    snapshot_id: UUID
    activity_id: UUID
    default_worktree_path: str
    lease_id: UUID
    lease_revision: PositiveInt64
    lease_expires_at_ms: UnixTimestampMs
    mcp_grant: McpGrantDto | None
    permissions: ExecutionPermissionsDto
    timeouts: ExecutionTimeoutsDto
    dispatched_at_ms: UnixTimestampMs | None
    clean_exit_output_commit_oid: str | None
    clean_exit_output_tree_blake3_hex: str | None
    allow_subagents: bool

    def to_dict(self) -> DispatchDagRunTurnRequestDict:
        """Serialize all source request controls, including explicit nulls.

        Args:
            None.
        Return:
            Closed typed DAG-run dispatch request.
        """
        mcp_grant = self.mcp_grant.to_dict() if self.mcp_grant is not None else None
        result = DispatchDagRunTurnRequestDict(
            snapshotRequestId=str(self.snapshot_request_id),
            snapshotId=str(self.snapshot_id),
            activityId=str(self.activity_id),
            defaultWorktreePath=self.default_worktree_path,
            leaseId=str(self.lease_id),
            leaseRevision=self.lease_revision,
            leaseExpiresAtMs=self.lease_expires_at_ms,
            mcpGrant=mcp_grant,
            permissions=self.permissions.to_dict(),
            timeouts=self.timeouts.to_dict(),
            dispatchedAtMs=self.dispatched_at_ms,
            cleanExitOutputCommitOid=self.clean_exit_output_commit_oid,
            cleanExitOutputTreeBlake3Hex=self.clean_exit_output_tree_blake3_hex,
            allowSubagents=self.allow_subagents,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SwitchDagRunMemberModelCommandDto:
    """Immutable source request for changing a DAG-run member's model Profile."""

    new_profile_id: UUID | None
    request_id: UUID | None
    profile_id: UUID | None
    expected_profile_revision: PositiveInt64 | None
    new_preference: ExecutionPreferenceDto | None

    def to_dict(self) -> SwitchDagRunMemberModelRequestDict:
        """Serialize one of the source-supported Profile switch requests.

        Args:
            None.
        Return:
            Closed typed model-switch request.
        """
        new_preference = self.new_preference.to_dict() if self.new_preference is not None else None
        new_profile_id = str(self.new_profile_id) if self.new_profile_id is not None else None
        request_id = str(self.request_id) if self.request_id is not None else None
        profile_id = str(self.profile_id) if self.profile_id is not None else None
        result = SwitchDagRunMemberModelRequestDict(
            newProfileId=new_profile_id,
            requestId=request_id,
            profileId=profile_id,
            expectedProfileRevision=self.expected_profile_revision,
            newPreference=new_preference,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunClaimedTurnBatchDto:
    """Immutable source claimed turn batch and its parsed structured events."""

    dag_run_id: UUID
    member: DagRunMemberDto
    snapshot_id: UUID
    committed_seen_seq: UInt64
    inflight_target_seq: UInt64
    events: tuple[DagRunEventDto, ...]
    total_body_bytes: UInt64

    def to_dict(self) -> DagRunClaimedTurnBatchDict:
        """Serialize the claimed turn batch through its closed typed dictionary.

        Args:
            None.
        Return:
            Closed typed DAG-run claimed turn batch result.
        """
        from app.shared.types.threaded_mapping import threaded_map

        events = threaded_map(lambda event: event.to_dict(), self.events)
        result = DagRunClaimedTurnBatchDict(
            dagRunId=self.dag_run_id,
            member=self.member.to_dict(),
            snapshotId=self.snapshot_id,
            committedSeenSeq=self.committed_seen_seq,
            inflightTargetSeq=self.inflight_target_seq,
            events=events,
            totalBodyBytes=self.total_body_bytes,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class CommittedExecutionSnapshotDto:
    """Immutable execution snapshot sealed immediately before dispatch."""

    snapshot_id: UUID
    workspace_id: UUID
    goal_id: UUID
    dag_revision: DagRevision
    node_id: UUID
    assignment_id: UUID
    attempt: WorkAttempt
    activity_id: UUID
    profile_id: UUID
    profile_revision: PositiveInt64
    resolved_engine: str
    resolved_model: str
    resolved_reasoning: str | None
    role_prompt_digest_hex: str | None
    worktree_path: str
    lease_id: UUID
    lease_revision: UInt64
    lease_expires_at_ms: UnixTimestampMs
    mcp_grant: McpGrantDto | None
    permissions: ExecutionPermissionsDto
    timeouts: ExecutionTimeoutsDto
    committed_at_ms: UnixTimestampMs

    def to_dict(self) -> CommittedExecutionSnapshotDict:
        """Serialize the frozen snapshot using source field names.

        Args:
            None.
        Return:
            Closed typed committed execution snapshot.
        """
        mcp_grant = self.mcp_grant.to_dict() if self.mcp_grant is not None else None
        result = CommittedExecutionSnapshotDict(
            snapshotId=self.snapshot_id,
            workspaceId=self.workspace_id,
            goalId=self.goal_id,
            dagRevision=self.dag_revision,
            nodeId=self.node_id,
            assignmentId=self.assignment_id,
            attempt=self.attempt,
            activityId=self.activity_id,
            profileId=self.profile_id,
            profileRevision=self.profile_revision,
            resolvedEngine=self.resolved_engine,
            resolvedModel=self.resolved_model,
            resolvedReasoning=self.resolved_reasoning,
            rolePromptDigestHex=self.role_prompt_digest_hex,
            worktreePath=self.worktree_path,
            leaseId=self.lease_id,
            leaseRevision=self.lease_revision,
            leaseExpiresAtMs=self.lease_expires_at_ms,
            mcpGrant=mcp_grant,
            permissions=self.permissions.to_dict(),
            timeouts=self.timeouts.to_dict(),
            committedAtMs=self.committed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchedTurnSupervisionDto:
    """Immutable supervision state and durable launch-ledger result."""

    status: str
    ledger: LaunchLedgerRecordDto
    exit_code: SignedInt32 | None
    termination: str | None
    unknown_reason: str | None

    def to_dict(self) -> DispatchedTurnSupervisionDict:
        """Serialize process supervision and launch-ledger fields.

        Args:
            None.
        Return:
            Closed typed dispatch supervision result.
        """
        result = DispatchedTurnSupervisionDict(
            status=self.status,
            ledger=self.ledger.to_dict(),
            exitCode=self.exit_code,
            termination=self.termination,
            unknownReason=self.unknown_reason,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelAutoFailoverReceiptDto:
    """Immutable receipt for one automatic model switch after a failed turn."""

    workspace_id: UUID
    dag_run_id: UUID
    member_id: UUID
    roster_name: str
    from_provider: str
    from_model_id: str
    to_provider: str
    to_model_id: str
    to_effect: str
    failure_kind: str
    cooldown_until_ms: UnixTimestampMs
    switch_ordinal_for_turn: UInt32
    preserved_committed_seen_seq: UInt64
    switched_at_ms: UnixTimestampMs

    def to_dict(self) -> ModelAutoFailoverReceiptDict:
        """Serialize the failover receipt using source field names.

        Args:
            None.
        Return:
            Closed typed automatic model-failover receipt.
        """
        result = ModelAutoFailoverReceiptDict(
            workspaceId=self.workspace_id,
            dagRunId=self.dag_run_id,
            memberId=self.member_id,
            rosterName=self.roster_name,
            fromProvider=self.from_provider,
            fromModelId=self.from_model_id,
            toProvider=self.to_provider,
            toModelId=self.to_model_id,
            toEffect=self.to_effect,
            failureKind=self.failure_kind,
            cooldownUntilMs=self.cooldown_until_ms,
            switchOrdinalForTurn=self.switch_ordinal_for_turn,
            preservedCommittedSeenSeq=self.preserved_committed_seen_seq,
            switchedAtMs=self.switched_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchedTurnDispositionDto:
    """Immutable source-owned disposition for one completed dispatch."""

    kind: str
    member: DagRunMemberDto
    exit_code: SignedInt32 | None
    timed_out: bool
    auto_failover_receipt: ModelAutoFailoverReceiptDto | None

    def to_dict(self) -> DispatchedTurnDispositionDict:
        """Serialize the member disposition using source field names.

        Args:
            None.
        Return:
            Closed typed turn disposition result.
        """
        receipt = self.auto_failover_receipt
        result = DispatchedTurnDispositionDict(
            kind=self.kind,
            member=self.member.to_dict(),
            exitCode=self.exit_code,
            timedOut=self.timed_out,
            autoFailoverReceipt=receipt.to_dict() if receipt is not None else None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchDagRunTurnInnerDto:
    """Immutable full receipt for one dispatched and supervised member turn."""

    claimed_batch: DagRunClaimedTurnBatchDto
    committed_snapshot: CommittedExecutionSnapshotDto
    supervision: DispatchedTurnSupervisionDto
    disposition: DispatchedTurnDispositionDto
    used_parent_spawner_slot: bool

    def to_dict(self) -> DispatchDagRunTurnResponseDict:
        """Serialize the full dispatch result using closed nested dictionaries.

        Args:
            None.
        Return:
            Closed typed DAG-run dispatch response.
        """
        result = DispatchDagRunTurnResponseDict(
            claimedBatch=self.claimed_batch.to_dict(),
            committedSnapshot=self.committed_snapshot.to_dict(),
            supervision=self.supervision.to_dict(),
            disposition=self.disposition.to_dict(),
            usedParentSpawnerSlot=self.used_parent_spawner_slot,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunModelSwitchInnerDto:
    """Immutable model-switch receipt for one DAG-run member."""

    member: DagRunMemberDto
    profile_id: UUID
    profile_revision: PositiveInt64
    resolved_preference: ExecutionPreferenceDto

    def to_dict(self) -> DagRunModelSwitchResponseDict:
        """Serialize the model switch with validated Profile preference values.

        Args:
            None.
        Return:
            Closed typed model-switch result.
        """
        result = DagRunModelSwitchResponseDict(
            member=self.member.to_dict(),
            profileId=self.profile_id,
            profileRevision=self.profile_revision,
            resolvedPreference=self.resolved_preference.to_schema_dict(),
        )
        return result
