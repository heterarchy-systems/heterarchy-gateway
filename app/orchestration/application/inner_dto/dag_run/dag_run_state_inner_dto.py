"""Immutable DTOs for reusable Orchestration DAG-run wire records."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPreferenceDto,
    PrincipalIdentityDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunAcceptanceCriterionDict,
    DagRunConvergenceGateDict,
    DagRunDict,
    DagRunEventDict,
    DagRunMemberDict,
    DagRunMemberIdentityDict,
    DagRunMemberIdentityRequestDict,
    DagRunPanelSeatDict,
    DagRunVerdictDict,
    DagRunVerificationPanelDict,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunRevision,
    DagRunSnapshotAttempt,
    DagRunUInt8,
)
from app.orchestration.schema.types.orchestration_types import Int64, UInt32, UInt64
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunAcceptanceCriterionStatusEnum,
    DagRunEventAuthorKindEnum,
    DagRunMemberStateEnum,
    DagRunPanelSeatKindEnum,
    DagRunRoleKindEnum,
    DagRunStateEnum,
    DagRunVerdictOutcomeEnum,
    DagRunWorkspaceModeEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunDto:
    """Immutable canonical DAG-run response record."""

    dag_run_id: UUID
    workspace_id: UUID
    title: str
    state: DagRunStateEnum
    execution_plan: ExecutionPlanKindEnum
    staffing_policy: StaffingPolicyKindEnum
    max_members: UInt32
    max_spawn_depth: DagRunUInt8
    max_total_turns: UInt64
    total_turns_used: UInt64
    required_verifier_quorum: UInt32
    baseline_commit_oid: str
    baseline_tree_blake3_hex: str
    converged_commit_oid: str | None
    converged_tree_blake3_hex: str | None
    converged_diff_digest_hex: str | None
    settlement_request_id: UUID | None
    revision: DagRunRevision
    created_at_ms: Int64
    updated_at_ms: Int64
    replayed: bool
    excluded_models: tuple[str, ...]
    team_id: UUID | None
    organization_id: UUID | None

    def to_dict(self) -> DagRunDict:
        """Serialize the run with typed nested UUID and enum values.

        Args:
            None.
        Return:
            Complete typed DAG-run result.
        """
        result = DagRunDict(
            dagRunId=self.dag_run_id,
            workspaceId=self.workspace_id,
            title=self.title,
            state=self.state,
            executionPlan=self.execution_plan,
            staffingPolicy=self.staffing_policy,
            maxMembers=self.max_members,
            maxSpawnDepth=self.max_spawn_depth,
            maxTotalTurns=self.max_total_turns,
            totalTurnsUsed=self.total_turns_used,
            requiredVerifierQuorum=self.required_verifier_quorum,
            baselineCommitOid=self.baseline_commit_oid,
            baselineTreeBlake3Hex=self.baseline_tree_blake3_hex,
            convergedCommitOid=self.converged_commit_oid,
            convergedTreeBlake3Hex=self.converged_tree_blake3_hex,
            convergedDiffDigestHex=self.converged_diff_digest_hex,
            settlementRequestId=self.settlement_request_id,
            revision=self.revision,
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
            replayed=self.replayed,
            excludedModels=list(self.excluded_models),
            teamId=self.team_id,
            organizationId=self.organization_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunMemberIdentityDto:
    """Immutable three-axis identity attached to a DAG-run member."""

    profile_id: UUID
    participant_id: UUID
    principal: PrincipalIdentityDto

    def to_dict(self) -> DagRunMemberIdentityDict:
        """Serialize identity with typed UUID and principal enum values.

        Args:
            None.
        Return:
            Complete typed DAG-run member identity.
        """
        result = DagRunMemberIdentityDict(
            profileId=self.profile_id,
            participantId=self.participant_id,
            principal=self.principal.to_schema_dict(),
        )
        return result

    def to_request_dict(self) -> DagRunMemberIdentityRequestDict:
        """Serialize identity to primitive request JSON values.

        Args:
            None.
        Return:
            Complete request-compatible identity dictionary.
        """
        result = DagRunMemberIdentityRequestDict(
            profileId=str(self.profile_id),
            participantId=str(self.participant_id),
            principal=self.principal.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunMemberDto:
    """Immutable canonical DAG-run member response record."""

    member_id: UUID
    dag_run_id: UUID
    workspace_id: UUID
    roster_name: str
    role_kind: DagRunRoleKindEnum
    parent_member_id: UUID | None
    spawn_depth: DagRunUInt8
    workspace_mode: DagRunWorkspaceModeEnum
    worktree_path: str | None
    member_state: DagRunMemberStateEnum
    identity: DagRunMemberIdentityDto
    execution_preference: ExecutionPreferenceDto | None
    committed_seen_seq: UInt64
    inflight_target_seq: UInt64
    queued_wake_seq: UInt64
    active_snapshot_id: UUID | None
    latest_snapshot_id: UUID | None
    latest_snapshot_attempt: DagRunSnapshotAttempt | None
    attempt_epoch: UInt64
    turns_used: UInt64
    last_output_commit_oid: str | None
    last_output_tree_blake3_hex: str | None
    created_at_ms: Int64
    updated_at_ms: Int64

    def to_dict(self) -> DagRunMemberDict:
        """Serialize the member with typed UUID and enum values.

        Args:
            None.
        Return:
            Complete typed DAG-run member result.
        """
        execution_preference = (
            self.execution_preference.to_schema_dict()
            if self.execution_preference is not None
            else None
        )
        result = DagRunMemberDict(
            memberId=self.member_id,
            dagRunId=self.dag_run_id,
            workspaceId=self.workspace_id,
            rosterName=self.roster_name,
            roleKind=self.role_kind,
            parentMemberId=self.parent_member_id,
            spawnDepth=self.spawn_depth,
            workspaceMode=self.workspace_mode,
            worktreePath=self.worktree_path,
            memberState=self.member_state,
            identity=self.identity.to_dict(),
            executionPreference=execution_preference,
            committedSeenSeq=self.committed_seen_seq,
            inflightTargetSeq=self.inflight_target_seq,
            queuedWakeSeq=self.queued_wake_seq,
            activeSnapshotId=self.active_snapshot_id,
            latestSnapshotId=self.latest_snapshot_id,
            latestSnapshotAttempt=self.latest_snapshot_attempt,
            attemptEpoch=self.attempt_epoch,
            turnsUsed=self.turns_used,
            lastOutputCommitOid=self.last_output_commit_oid,
            lastOutputTreeBlake3Hex=self.last_output_tree_blake3_hex,
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunEventDto:
    """Immutable canonical structured DAG-run event record."""

    event_id: UUID
    workspace_id: UUID
    dag_run_id: UUID
    seq: UInt64
    author_kind: DagRunEventAuthorKindEnum
    author_member_id: UUID | None
    author_name: str
    author_epoch: UInt64 | None
    body: str
    created_at_ms: Int64

    def to_dict(self) -> DagRunEventDict:
        """Serialize the structured event with typed UUID and enum values.

        Args:
            None.
        Return:
            Complete typed DAG-run event.
        """
        result = DagRunEventDict(
            eventId=self.event_id,
            workspaceId=self.workspace_id,
            dagRunId=self.dag_run_id,
            seq=self.seq,
            authorKind=self.author_kind,
            authorMemberId=self.author_member_id,
            authorName=self.author_name,
            authorEpoch=self.author_epoch,
            body=self.body,
            createdAtMs=self.created_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunPanelSeatDto:
    """Immutable verification panel seat record."""

    member_id: UUID
    seat_kind: DagRunPanelSeatKindEnum
    assigned_at_ms: Int64

    def to_dict(self) -> DagRunPanelSeatDict:
        """Serialize the panel seat with typed UUID and enum values.

        Args:
            None.
        Return:
            Complete typed panel seat.
        """
        result = DagRunPanelSeatDict(
            memberId=self.member_id,
            seatKind=self.seat_kind,
            assignedAtMs=self.assigned_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunVerificationPanelDto:
    """Immutable verification panel response record."""

    panel_id: UUID
    dag_run_id: UUID
    workspace_id: UUID
    required_quorum: UInt32
    auto_created: bool
    seats: tuple[DagRunPanelSeatDto, ...]
    created_at_ms: Int64
    replayed: bool

    def to_dict(self) -> DagRunVerificationPanelDict:
        """Serialize the panel with typed UUID and nested seat values.

        Args:
            None.
        Return:
            Complete typed verification panel.
        """
        result = DagRunVerificationPanelDict(
            panelId=self.panel_id,
            dagRunId=self.dag_run_id,
            workspaceId=self.workspace_id,
            requiredQuorum=self.required_quorum,
            autoCreated=self.auto_created,
            seats=[seat.to_dict() for seat in self.seats],
            createdAtMs=self.created_at_ms,
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunVerdictDto:
    """Immutable recorded DAG-run verifier verdict."""

    verdict_id: UUID
    request_id: UUID
    panel_id: UUID
    dag_run_id: UUID
    verifier_member_id: UUID
    outcome: DagRunVerdictOutcomeEnum
    reviewed_diff_digest_hex: str
    rationale: str
    recorded_at_ms: Int64
    replayed: bool

    def to_dict(self) -> DagRunVerdictDict:
        """Serialize the verdict with typed UUID and outcome values.

        Args:
            None.
        Return:
            Complete typed DAG-run verdict.
        """
        result = DagRunVerdictDict(
            verdictId=self.verdict_id,
            requestId=self.request_id,
            panelId=self.panel_id,
            dagRunId=self.dag_run_id,
            verifierMemberId=self.verifier_member_id,
            outcome=self.outcome,
            reviewedDiffDigestHex=self.reviewed_diff_digest_hex,
            rationale=self.rationale,
            recordedAtMs=self.recorded_at_ms,
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunConvergenceGateDto:
    """Immutable verified quorum proof attached to convergence."""

    panel_id: UUID
    dag_run_id: UUID
    converged_diff_digest_hex: str
    required_quorum: UInt32
    accepted_verdicts: tuple[DagRunVerdictDto, ...]

    def to_dict(self) -> DagRunConvergenceGateDict:
        """Serialize the quorum gate with typed nested verdict values.

        Args:
            None.
        Return:
            Complete typed DAG-run convergence gate.
        """
        result = DagRunConvergenceGateDict(
            panelId=self.panel_id,
            dagRunId=self.dag_run_id,
            convergedDiffDigestHex=self.converged_diff_digest_hex,
            requiredQuorum=self.required_quorum,
            acceptedVerdicts=[verdict.to_dict() for verdict in self.accepted_verdicts],
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunAcceptanceCriterionDto:
    """Immutable acceptance criterion with its current Orchestration evaluation."""

    id: str
    text: str
    status: DagRunAcceptanceCriterionStatusEnum
    evidence: str | None

    def to_dict(self) -> DagRunAcceptanceCriterionDict:
        """Serialize the criterion with its typed evaluation status.

        Args:
            None.
        Return:
            Complete typed acceptance criterion.
        """
        result = DagRunAcceptanceCriterionDict(
            id=self.id,
            text=self.text,
            status=self.status,
            evidence=self.evidence,
        )
        return result
