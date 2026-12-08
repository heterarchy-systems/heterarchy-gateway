"""Immutable Forge DAG-run settlement and purge result DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunPurgeResponseDict,
    ForgeDagRunSettledEffectFactResponseDict,
    ForgeDagRunSettledOutboxEntryResponseDict,
    ForgeDagRunSettlementGetResponseDict,
    ForgeDagRunSettlementReceiptResponseDict,
    ForgeDagRunSettleResponseDict,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettledEffectFactResult,
    ForgeDagRunSettledOutboxEntryResult,
    ForgeDagRunSettlementGetResult,
    ForgeDagRunSettlementReceiptResult,
    ForgeDagRunSettleResult,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeResult,
)
from app.shared.ingredient_element.forge.forge_enums import SettlementJournalStateEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettlementReceiptInnerDto:
    """Immutable result DTO for a DAG-run settlement receipt."""

    settlement_id: str
    dag_run_id: UUID
    state: SettlementJournalStateEnum
    settled_at_ms: int
    baseline_commit_oid: str
    converged_commit_oid: str
    baseline_tree_blake3: str
    settled_tree_blake3: str
    converged_diff_digest: str
    settled_file_count: int
    upserted_paths: tuple[str, ...]
    deleted_paths: tuple[str, ...]

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunSettlementReceiptResult,
    ) -> ForgeDagRunSettlementReceiptInnerDto:
        """Capture one validated settlement receipt schema.

        Args:
            response: Validated Gateway settlement receipt schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            settlement_id=response.settlement_id,
            dag_run_id=response.dag_run_id,
            state=SettlementJournalStateEnum(response.state),
            settled_at_ms=response.settled_at_ms,
            baseline_commit_oid=response.baseline_commit_oid,
            converged_commit_oid=response.converged_commit_oid,
            baseline_tree_blake3=response.baseline_tree_blake3,
            settled_tree_blake3=response.settled_tree_blake3,
            converged_diff_digest=response.converged_diff_digest,
            settled_file_count=response.settled_file_count,
            upserted_paths=tuple(response.upserted_paths),
            deleted_paths=tuple(response.deleted_paths),
        )
        return result

    def to_dict(self) -> ForgeDagRunSettlementReceiptResponseDict:
        """Serialize every settlement receipt field to its typed response.

        Args:
            None.
        Return:
            Complete settlement receipt response dictionary.
        """
        result: ForgeDagRunSettlementReceiptResponseDict = ForgeDagRunSettlementReceiptResponseDict(
            settlement_id=self.settlement_id,
            dag_run_id=self.dag_run_id,
            state=self.state,
            settled_at_ms=self.settled_at_ms,
            baseline_commit_oid=self.baseline_commit_oid,
            converged_commit_oid=self.converged_commit_oid,
            baseline_tree_blake3=self.baseline_tree_blake3,
            settled_tree_blake3=self.settled_tree_blake3,
            converged_diff_digest=self.converged_diff_digest,
            settled_file_count=self.settled_file_count,
            upserted_paths=list(self.upserted_paths),
            deleted_paths=list(self.deleted_paths),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettleInnerDto:
    """Immutable result DTO for a DAG-run settlement operation."""

    receipt: ForgeDagRunSettlementReceiptInnerDto
    outbox_sequence: int | None

    @classmethod
    def from_schema(cls, response: ForgeDagRunSettleResult) -> ForgeDagRunSettleInnerDto:
        """Capture one validated settlement operation schema.

        Args:
            response: Validated Gateway settlement response schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            receipt=ForgeDagRunSettlementReceiptInnerDto.from_schema(response=response.receipt),
            outbox_sequence=response.outbox_sequence,
        )
        return result

    def to_dict(self) -> ForgeDagRunSettleResponseDict:
        """Serialize settlement receipt and nullable outbox sequence.

        Args:
            None.
        Return:
            Complete settlement result response dictionary.
        """
        result: ForgeDagRunSettleResponseDict = ForgeDagRunSettleResponseDict(
            receipt=self.receipt.to_dict(),
            outbox_sequence=self.outbox_sequence,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettledEffectFactInnerDto:
    """Immutable result DTO for the DAG-run settled effect fact."""

    settlement_id: UUID
    workspace_id: UUID
    activity_id: UUID | None
    dag_run_id: UUID
    settled_file_count: int
    settled_tree_digest: str
    converged_diff_digest: str
    coordinator_agent_id: UUID
    coordinator_session_id: UUID | None
    settled_at_ms: int

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunSettledEffectFactResult,
    ) -> ForgeDagRunSettledEffectFactInnerDto:
        """Capture one validated DAG-run effect fact schema.

        Args:
            response: Validated Gateway effect fact schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            settlement_id=response.settlement_id,
            workspace_id=response.workspace_id,
            activity_id=response.activity_id,
            dag_run_id=response.dag_run_id,
            settled_file_count=response.settled_file_count,
            settled_tree_digest=response.settled_tree_digest,
            converged_diff_digest=response.converged_diff_digest,
            coordinator_agent_id=response.coordinator_agent_id,
            coordinator_session_id=response.coordinator_session_id,
            settled_at_ms=response.settled_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunSettledEffectFactResponseDict:
        """Serialize the kind-six DAG-run settled fact.

        Args:
            None.
        Return:
            Complete effect fact response dictionary.
        """
        result: ForgeDagRunSettledEffectFactResponseDict = ForgeDagRunSettledEffectFactResponseDict(
            kind="dag_run_settled",
            settlement_id=self.settlement_id,
            workspace_id=self.workspace_id,
            activity_id=self.activity_id,
            dag_run_id=self.dag_run_id,
            settled_file_count=self.settled_file_count,
            settled_tree_digest=self.settled_tree_digest,
            converged_diff_digest=self.converged_diff_digest,
            coordinator_agent_id=self.coordinator_agent_id,
            coordinator_session_id=self.coordinator_session_id,
            settled_at_ms=self.settled_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettledOutboxEntryInnerDto:
    """Immutable result DTO for a DAG-run settlement outbox row."""

    sequence: int
    migration_id: UUID
    destination_id: UUID
    workspace_id: UUID
    fact: ForgeDagRunSettledEffectFactInnerDto

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunSettledOutboxEntryResult,
    ) -> ForgeDagRunSettledOutboxEntryInnerDto:
        """Capture one validated outbox entry schema.

        Args:
            response: Validated Gateway outbox entry schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            sequence=response.sequence,
            migration_id=response.migration_id,
            destination_id=response.destination_id,
            workspace_id=response.workspace_id,
            fact=ForgeDagRunSettledEffectFactInnerDto.from_schema(response=response.fact),
        )
        return result

    def to_dict(self) -> ForgeDagRunSettledOutboxEntryResponseDict:
        """Serialize the outbox identity and typed effect fact.

        Args:
            None.
        Return:
            Complete outbox entry response dictionary.
        """
        result: ForgeDagRunSettledOutboxEntryResponseDict = (
            ForgeDagRunSettledOutboxEntryResponseDict(
                sequence=self.sequence,
                migration_id=self.migration_id,
                destination_id=self.destination_id,
                workspace_id=self.workspace_id,
                fact=self.fact.to_dict(),
            )
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettlementGetInnerDto:
    """Immutable result DTO for a DAG-run settlement lookup."""

    workspace_id: UUID
    dag_run_id: UUID
    receipt: ForgeDagRunSettlementReceiptInnerDto | None
    outbox_entry: ForgeDagRunSettledOutboxEntryInnerDto | None

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunSettlementGetResult,
    ) -> ForgeDagRunSettlementGetInnerDto:
        """Capture one validated settlement lookup schema.

        Args:
            response: Validated Gateway settlement lookup schema.
        Return:
            Immutable result DTO.
        """
        receipt = response.receipt
        receipt_dto = (
            ForgeDagRunSettlementReceiptInnerDto.from_schema(response=receipt)
            if receipt is not None
            else None
        )
        outbox_entry = response.outbox_entry
        outbox_dto = (
            ForgeDagRunSettledOutboxEntryInnerDto.from_schema(response=outbox_entry)
            if outbox_entry is not None
            else None
        )
        result = cls(
            workspace_id=response.workspace_id,
            dag_run_id=response.dag_run_id,
            receipt=receipt_dto,
            outbox_entry=outbox_dto,
        )
        return result

    def to_dict(self) -> ForgeDagRunSettlementGetResponseDict:
        """Serialize the settlement lookup with both nullable projections.

        Args:
            None.
        Return:
            Complete settlement lookup response dictionary.
        """
        receipt = self.receipt.to_dict() if self.receipt is not None else None
        outbox_entry = self.outbox_entry.to_dict() if self.outbox_entry is not None else None
        result: ForgeDagRunSettlementGetResponseDict = ForgeDagRunSettlementGetResponseDict(
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
            receipt=receipt,
            outbox_entry=outbox_entry,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunPurgeInnerDto:
    """Immutable result DTO for a DAG-run purge."""

    workspace_id: UUID
    dag_run_id: UUID
    purged: bool

    @classmethod
    def from_schema(cls, response: ForgeDagRunPurgeResult) -> ForgeDagRunPurgeInnerDto:
        """Capture one validated DAG-run purge schema.

        Args:
            response: Validated Gateway purge response schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            workspace_id=response.workspace_id,
            dag_run_id=response.dag_run_id,
            purged=response.purged,
        )
        return result

    def to_dict(self) -> ForgeDagRunPurgeResponseDict:
        """Serialize the DAG-run purge result.

        Args:
            None.
        Return:
            Complete purge response dictionary.
        """
        result: ForgeDagRunPurgeResponseDict = ForgeDagRunPurgeResponseDict(
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
            purged=self.purged,
        )
        return result
