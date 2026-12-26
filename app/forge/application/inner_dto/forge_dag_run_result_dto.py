"""Immutable Forge DAG-run result and projection DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunConflictResponseDict,
    ForgeDagRunConvergedResponseDict,
    ForgeDagRunMemberOutputResponseDict,
    ForgeDagRunWorkspaceGetResponseDict,
    ForgeDagRunWorkspaceReceiptResponseDict,
)
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberOutputResult,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergedResult,
    ForgeDagRunConvergeResult,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunWorkspaceGetResult,
    ForgeDagRunWorkspaceReceiptResult,
)
from app.shared.ingredient_element.forge.forge_enums import (
    DagRunConvergenceStatusEnum,
    DagRunWorkspaceModeEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunMemberOutputInnerDto:
    """Immutable result DTO for a captured member workspace output."""

    dag_run_id: UUID
    member_id: UUID
    mode: DagRunWorkspaceModeEnum
    input_commit_oid: str
    output_commit_oid: str
    initial_tree_blake3: str
    final_tree_blake3: str
    final_file_count: int
    changed_paths: tuple[str, ...]
    diff_digest: str
    captured_at_ms: int

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunMemberOutputResult,
    ) -> ForgeDagRunMemberOutputInnerDto:
        """Capture one validated output schema as an immutable result DTO.

        Args:
            response: Validated Gateway output response schema.
        Return:
            Immutable result DTO.
        """
        result = cls(
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
            mode=DagRunWorkspaceModeEnum(response.mode),
            input_commit_oid=response.input_commit_oid,
            output_commit_oid=response.output_commit_oid,
            initial_tree_blake3=response.initial_tree_blake3,
            final_tree_blake3=response.final_tree_blake3,
            final_file_count=response.final_file_count,
            changed_paths=tuple(response.changed_paths),
            diff_digest=response.diff_digest,
            captured_at_ms=response.captured_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunMemberOutputResponseDict:
        """Serialize the validated output result using typed fields.

        Args:
            None.
        Return:
            Complete member output response dictionary.
        """
        result: ForgeDagRunMemberOutputResponseDict = ForgeDagRunMemberOutputResponseDict(
            dag_run_id=self.dag_run_id,
            member_id=self.member_id,
            mode=self.mode,
            input_commit_oid=self.input_commit_oid,
            output_commit_oid=self.output_commit_oid,
            initial_tree_blake3=self.initial_tree_blake3,
            final_tree_blake3=self.final_tree_blake3,
            final_file_count=self.final_file_count,
            changed_paths=list(self.changed_paths),
            diff_digest=self.diff_digest,
            captured_at_ms=self.captured_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunWorkspaceReceiptInnerDto:
    """Immutable result DTO for a provisioned member workspace."""

    dag_run_id: UUID
    member_id: UUID
    mode: DagRunWorkspaceModeEnum
    worktree_path: str
    provisioned_at_ms: int
    initial_tree_blake3: str
    initial_file_count: int
    input_commit_oid: str
    source_scope_digest: str | None
    completed: ForgeDagRunMemberOutputInnerDto | None

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunWorkspaceReceiptResult,
    ) -> ForgeDagRunWorkspaceReceiptInnerDto:
        """Capture one validated workspace receipt schema.

        Args:
            response: Validated Gateway workspace receipt schema.
        Return:
            Immutable result DTO.
        """
        completed = response.completed
        completed_dto = (
            ForgeDagRunMemberOutputInnerDto.from_schema(response=completed)
            if completed is not None
            else None
        )
        result = cls(
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
            mode=DagRunWorkspaceModeEnum(response.mode),
            worktree_path=response.worktree_path,
            provisioned_at_ms=response.provisioned_at_ms,
            initial_tree_blake3=response.initial_tree_blake3,
            initial_file_count=response.initial_file_count,
            input_commit_oid=response.input_commit_oid,
            source_scope_digest=response.source_scope_digest,
            completed=completed_dto,
        )
        return result

    def to_dict(self) -> ForgeDagRunWorkspaceReceiptResponseDict:
        """Serialize the provisioned workspace result with nullable fields.

        Args:
            None.
        Return:
            Complete workspace receipt response dictionary.
        """
        completed = self.completed.to_dict() if self.completed is not None else None
        result: ForgeDagRunWorkspaceReceiptResponseDict = ForgeDagRunWorkspaceReceiptResponseDict(
            dag_run_id=self.dag_run_id,
            member_id=self.member_id,
            mode=self.mode,
            worktree_path=self.worktree_path,
            provisioned_at_ms=self.provisioned_at_ms,
            initial_tree_blake3=self.initial_tree_blake3,
            initial_file_count=self.initial_file_count,
            input_commit_oid=self.input_commit_oid,
            source_scope_digest=self.source_scope_digest,
            completed=completed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunWorkspaceGetInnerDto:
    """Immutable result DTO for a DAG-run workspace lookup."""

    workspace_id: UUID
    dag_run_id: UUID
    member_id: UUID
    found: bool
    receipt: ForgeDagRunWorkspaceReceiptInnerDto | None

    @classmethod
    def from_schema(
        cls,
        response: ForgeDagRunWorkspaceGetResult,
    ) -> ForgeDagRunWorkspaceGetInnerDto:
        """Capture one validated workspace lookup schema.

        Args:
            response: Validated Gateway workspace lookup schema.
        Return:
            Immutable result DTO.
        """
        receipt = response.receipt
        receipt_dto = (
            ForgeDagRunWorkspaceReceiptInnerDto.from_schema(response=receipt)
            if receipt is not None
            else None
        )
        result = cls(
            workspace_id=response.workspace_id,
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
            found=response.found,
            receipt=receipt_dto,
        )
        return result

    def to_dict(self) -> ForgeDagRunWorkspaceGetResponseDict:
        """Serialize the workspace lookup with its source presence flag.

        Args:
            None.
        Return:
            Complete workspace lookup response dictionary.
        """
        receipt = self.receipt.to_dict() if self.receipt is not None else None
        result: ForgeDagRunWorkspaceGetResponseDict = ForgeDagRunWorkspaceGetResponseDict(
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
            member_id=self.member_id,
            found=self.found,
            receipt=receipt,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunConvergedInnerDto:
    """Immutable result DTO for a successful DAG-run convergence."""

    dag_run_id: UUID
    converged_commit_oid: str
    converged_tree_blake3: str
    converged_diff_digest: str
    changed_files: tuple[str, ...]

    def to_dict(self) -> ForgeDagRunConvergedResponseDict:
        """Serialize the tagged successful convergence result.

        Args:
            None.
        Return:
            Closed converged result dictionary.
        """
        result: ForgeDagRunConvergedResponseDict = ForgeDagRunConvergedResponseDict(
            status=DagRunConvergenceStatusEnum.CONVERGED.value,
            dag_run_id=self.dag_run_id,
            converged_commit_oid=self.converged_commit_oid,
            converged_tree_blake3=self.converged_tree_blake3,
            converged_diff_digest=self.converged_diff_digest,
            changed_files=list(self.changed_files),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunConflictInnerDto:
    """Immutable result DTO for a valid DAG-run convergence conflict."""

    dag_run_id: UUID
    conflicting_member_id: UUID
    details: tuple[str, ...]

    def to_dict(self) -> ForgeDagRunConflictResponseDict:
        """Serialize the tagged conflict result.

        Args:
            None.
        Return:
            Closed conflict result dictionary.
        """
        result: ForgeDagRunConflictResponseDict = ForgeDagRunConflictResponseDict(
            status=DagRunConvergenceStatusEnum.CONFLICT.value,
            dag_run_id=self.dag_run_id,
            conflicting_member_id=self.conflicting_member_id,
            details=list(self.details),
        )
        return result


type ForgeDagRunConvergeInnerDto = ForgeDagRunConvergedInnerDto | ForgeDagRunConflictInnerDto


def converge_inner_dto(response: ForgeDagRunConvergeResult) -> ForgeDagRunConvergeInnerDto:
    """Map the validated convergence branch to its immutable result DTO.

    Args:
        response: Validated tagged Forge convergence result.
    Return:
        Immutable converged or conflict result DTO.
    """
    if isinstance(response.root, ForgeDagRunConvergedResult):
        result: ForgeDagRunConvergeInnerDto = ForgeDagRunConvergedInnerDto(
            dag_run_id=response.root.dag_run_id,
            converged_commit_oid=response.root.converged_commit_oid,
            converged_tree_blake3=response.root.converged_tree_blake3,
            converged_diff_digest=response.root.converged_diff_digest,
            changed_files=tuple(response.root.changed_files),
        )
        return result
    result = ForgeDagRunConflictInnerDto(
        dag_run_id=response.root.dag_run_id,
        conflicting_member_id=response.root.conflicting_member_id,
        details=tuple(response.root.details),
    )
    return result
