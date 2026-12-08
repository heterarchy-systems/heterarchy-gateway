"""Immutable request and response DTOs for East-West bridge operations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunConvergenceGateDto,
    DagRunDto,
)
from app.orchestration.application.inner_dto.types.forge_bridge_types import (
    ForgeConvergeDagRunRequestDict,
    ForgeConvergeDagRunResponseDict,
    ForgeSettleDagRunOutboxOptionalRequestDict,
    ForgeSettleDagRunRequestDict,
    ForgeSettleDagRunResponseDict,
    SyncAutonomyOutboxRequestDict,
    SyncAutonomyOutboxResponseDict,
)
from app.orchestration.schema.types.orchestration_types import Int64, UInt32, UInt64
from app.shared.filter_module.orchestration_filter import ForgeSettleDagRunOutboxOptionalFilter

_FORGE_SETTLE_DAG_RUN_OUTBOX_OPTIONAL_ADAPTER = TypeAdapter(
    ForgeSettleDagRunOutboxOptionalRequestDict
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeConvergeDagRunCommandDto:
    """Immutable Source converge request."""

    request_id: UUID
    session_id: UUID
    candidate_member_ids: tuple[UUID, ...]
    stage_candidate_only: bool

    def to_dict(self) -> ForgeConvergeDagRunRequestDict:
        """Serialize the complete converge command.

        Args:
            None.
        Return:
            Closed converge request dictionary.
        """
        result = ForgeConvergeDagRunRequestDict(
            requestId=str(self.request_id),
            sessionId=str(self.session_id),
            candidateMemberIds=[str(member_id) for member_id in self.candidate_member_ids],
            stageCandidateOnly=self.stage_candidate_only,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeSettleDagRunOutboxOptionsDto:
    """Optional outbox cursor values grouped for Source omission rules."""

    migration_id: UUID | None
    after_sequence: UInt64 | None

    def to_dict(self) -> ForgeSettleDagRunOutboxOptionalRequestDict:
        """Serialize only outbox fields whose Source values are present.

        Args:
            None.
        Return:
            Typed optional outbox request fields.
        """
        optional_fields = ForgeSettleDagRunOutboxOptionalFilter(
            migration_id=self.migration_id,
            after_sequence=self.after_sequence,
        ).to_body()
        result = _FORGE_SETTLE_DAG_RUN_OUTBOX_OPTIONAL_ADAPTER.validate_python(
            optional_fields,
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeSettleDagRunCommandDto:
    """Immutable Source settlement request."""

    request_id: UUID
    session_id: UUID
    activity_id: UUID | None
    coordinator_agent_id: UUID
    outbox_options: ForgeSettleDagRunOutboxOptionsDto
    purge_ephemeral: bool

    def to_dict(self) -> ForgeSettleDagRunRequestDict:
        """Serialize Source option fields only when they are present.

        Args:
            None.
        Return:
            Closed settlement request dictionary.
        """
        result = ForgeSettleDagRunRequestDict(
            requestId=str(self.request_id),
            sessionId=str(self.session_id),
            coordinatorAgentId=str(self.coordinator_agent_id),
            purgeEphemeral=self.purge_ephemeral,
        )
        if self.activity_id is not None:
            result["activityId"] = str(self.activity_id)
        result.update(self.outbox_options.to_dict())
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SyncAutonomyOutboxCommandDto:
    """Immutable bounded outbox synchronization request."""

    migration_id: UUID
    after_sequence: UInt64
    limit: UInt32 | None

    def to_dict(self) -> SyncAutonomyOutboxRequestDict:
        """Serialize the source cursor and omit an absent optional page size.

        Args:
            None.
        Return:
            Closed outbox sync request dictionary.
        """
        result = SyncAutonomyOutboxRequestDict(
            migrationId=str(self.migration_id),
            afterSequence=self.after_sequence,
        )
        if self.limit is not None:
            result["limit"] = self.limit
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SyncAutonomyOutboxResponseDto:
    """Immutable summary of one outbox reconciliation page."""

    applied_count: UInt64
    dag_settled_count: UInt64
    dag_run_settled_count: UInt64
    last_sequence: UInt64

    def to_dict(self) -> SyncAutonomyOutboxResponseDict:
        """Serialize the exact source synchronization counters.

        Args:
            None.
        Return:
            Closed outbox sync response dictionary.
        """
        result = SyncAutonomyOutboxResponseDict(
            appliedCount=self.applied_count,
            dagSettledCount=self.dag_settled_count,
            dagRunSettledCount=self.dag_run_settled_count,
            lastSequence=self.last_sequence,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeConvergeDagRunResponseDto:
    """Immutable convergence result and optional verified gate."""

    run: DagRunDto
    changed_files: tuple[str, ...]
    gate: DagRunConvergenceGateDto | None

    def to_dict(self) -> ForgeConvergeDagRunResponseDict:
        """Serialize the validated convergence projection.

        Args:
            None.
        Return:
            Closed convergence response dictionary.
        """
        gate = self.gate.to_dict() if self.gate is not None else None
        result = ForgeConvergeDagRunResponseDict(
            run=self.run.to_dict(),
            changedFiles=list(self.changed_files),
            gate=gate,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeSettleDagRunResponseDto:
    """Immutable settlement result with normalized optional outbox evidence."""

    run: DagRunDto
    gate: DagRunConvergenceGateDto
    settlement_id: UUID
    settled_file_count: UInt64
    settled_at_ms: Int64
    outbox_sequence: UInt64 | None
    outbox_sync: SyncAutonomyOutboxResponseDto | None
    purged_ephemeral: bool

    def to_dict(self) -> ForgeSettleDagRunResponseDict:
        """Serialize the settlement and nullable outbox observations.

        Args:
            None.
        Return:
            Closed settlement response dictionary.
        """
        result = ForgeSettleDagRunResponseDict(
            run=self.run.to_dict(),
            gate=self.gate.to_dict(),
            settlementId=self.settlement_id,
            settledFileCount=self.settled_file_count,
            settledAtMs=self.settled_at_ms,
            outboxSequence=self.outbox_sequence,
            outboxSync=self.outbox_sync.to_dict() if self.outbox_sync is not None else None,
            purgedEphemeral=self.purged_ephemeral,
        )
        return result
