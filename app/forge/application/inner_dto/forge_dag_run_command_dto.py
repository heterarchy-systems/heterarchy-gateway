"""Immutable Forge DAG-run command DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.forge.application.inner_dto.forge_envelope_dto import ForgeSessionActorDto
from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunConvergenceCandidateDict,
    ForgeDagRunConvergePayloadDict,
    ForgeDagRunMemberCapturePayloadDict,
    ForgeDagRunPurgePayloadDict,
    ForgeDagRunSettlementGetPayloadDict,
    ForgeDagRunSettlePayloadDict,
    ForgeDagRunWorkspaceGetPayloadDict,
    ForgeDagRunWorkspaceProvisionPayloadDict,
)
from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeSessionActorDict,
    ForgeWorkspaceScopeDict,
)
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberCaptureRequest,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergeRequest,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetRequest,
    ForgeDagRunSettleRequest,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeRequest,
    ForgeDagRunWorkspaceGetRequest,
    ForgeDagRunWorkspaceProvisionRequest,
)
from app.shared.filter_module.forge_filter import ForgeConvergenceCandidateOptionalFilter
from app.shared.ingredient_element.forge.forge_enums import DagRunWorkspaceModeEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunWorkspaceProvisionCommandDto:
    """Immutable command body provisioning one DAG-run member workspace."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: UUID
    member_id: UUID
    mode: DagRunWorkspaceModeEnum
    candidate_commit_oid: str | None
    observed_at_ms: int

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunWorkspaceProvisionRequest,
        scope: ForgeWorkspaceScopeDict,
        actor: ForgeSessionActorDto,
    ) -> ForgeDagRunWorkspaceProvisionCommandDto:
        """Build the immutable provision command from the validated boundary.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
            actor: Authenticated actor DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(
            scope=scope,
            actor=actor.to_dict(),
            dag_run_id=request.dag_run_id,
            member_id=request.member_id,
            mode=DagRunWorkspaceModeEnum(request.mode),
            candidate_commit_oid=request.candidate_commit_oid,
            observed_at_ms=request.observed_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunWorkspaceProvisionPayloadDict:
        """Serialize the provision payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.workspace_provision` payload dictionary.
        """
        result: ForgeDagRunWorkspaceProvisionPayloadDict = ForgeDagRunWorkspaceProvisionPayloadDict(
            scope=self.scope,
            actor=self.actor,
            dag_run_id=str(self.dag_run_id),
            member_id=str(self.member_id),
            mode=self.mode.value,
            candidate_commit_oid=self.candidate_commit_oid,
            observed_at_ms=self.observed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunWorkspaceGetCommandDto:
    """Immutable command body reading one member workspace receipt."""

    scope: ForgeWorkspaceScopeDict
    dag_run_id: UUID
    member_id: UUID

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunWorkspaceGetRequest,
        scope: ForgeWorkspaceScopeDict,
    ) -> ForgeDagRunWorkspaceGetCommandDto:
        """Build the workspace lookup command from its validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(scope=scope, dag_run_id=request.dag_run_id, member_id=request.member_id)
        return result

    def to_dict(self) -> ForgeDagRunWorkspaceGetPayloadDict:
        """Serialize the workspace lookup payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.workspace_get` payload dictionary.
        """
        result: ForgeDagRunWorkspaceGetPayloadDict = ForgeDagRunWorkspaceGetPayloadDict(
            scope=self.scope,
            dag_run_id=str(self.dag_run_id),
            member_id=str(self.member_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunMemberCaptureCommandDto:
    """Immutable command body capturing one member output."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: UUID
    member_id: UUID
    captured_at_ms: int

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunMemberCaptureRequest,
        scope: ForgeWorkspaceScopeDict,
        actor: ForgeSessionActorDto,
    ) -> ForgeDagRunMemberCaptureCommandDto:
        """Build the member capture command from the validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
            actor: Authenticated actor DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(
            scope=scope,
            actor=actor.to_dict(),
            dag_run_id=request.dag_run_id,
            member_id=request.member_id,
            captured_at_ms=request.captured_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunMemberCapturePayloadDict:
        """Serialize the member capture payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.member_capture` payload dictionary.
        """
        result: ForgeDagRunMemberCapturePayloadDict = ForgeDagRunMemberCapturePayloadDict(
            scope=self.scope,
            actor=self.actor,
            dag_run_id=str(self.dag_run_id),
            member_id=str(self.member_id),
            captured_at_ms=self.captured_at_ms,
        )
        return result


_FORGE_CONVERGENCE_CANDIDATE_ADAPTER = TypeAdapter(ForgeDagRunConvergenceCandidateDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunConvergenceCandidateDto:
    """Immutable member output expectation used by convergence."""

    member_id: UUID
    expected_output_commit_oid: str | None
    expected_diff_digest: str | None

    def to_dict(self) -> ForgeDagRunConvergenceCandidateDict:
        """Serialize only non-null candidate fields, matching Forge Serde.

        Args:
            None.
        Return:
            Closed candidate payload with absent optional members omitted.
        """
        base = ForgeDagRunConvergenceCandidateDict(member_id=str(self.member_id))
        optional_fields = ForgeConvergenceCandidateOptionalFilter(
            expected_output_commit_oid=self.expected_output_commit_oid,
            expected_diff_digest=self.expected_diff_digest,
        ).to_body()
        result = _FORGE_CONVERGENCE_CANDIDATE_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunConvergeCommandDto:
    """Immutable command body comparing member workspace outputs."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: UUID
    candidates: tuple[ForgeDagRunConvergenceCandidateDto, ...]
    observed_at_ms: int

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunConvergeRequest,
        scope: ForgeWorkspaceScopeDict,
        actor: ForgeSessionActorDto,
    ) -> ForgeDagRunConvergeCommandDto:
        """Build the convergence command from the validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
            actor: Authenticated actor DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        candidates = tuple(
            ForgeDagRunConvergenceCandidateDto(
                member_id=candidate.member_id,
                expected_output_commit_oid=candidate.expected_output_commit_oid,
                expected_diff_digest=candidate.expected_diff_digest,
            )
            for candidate in request.candidates
        )
        result = cls(
            scope=scope,
            actor=actor.to_dict(),
            dag_run_id=request.dag_run_id,
            candidates=candidates,
            observed_at_ms=request.observed_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunConvergePayloadDict:
        """Serialize the convergence payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.converge` payload dictionary.
        """
        result: ForgeDagRunConvergePayloadDict = ForgeDagRunConvergePayloadDict(
            scope=self.scope,
            actor=self.actor,
            dag_run_id=str(self.dag_run_id),
            candidates=[candidate.to_dict() for candidate in self.candidates],
            observed_at_ms=self.observed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettleCommandDto:
    """Immutable command body settling a converged DAG run."""

    scope: ForgeWorkspaceScopeDict
    activity_id: UUID | None
    actor: ForgeSessionActorDict
    coordinator_agent_id: UUID
    dag_run_id: UUID
    settlement_id: UUID
    converged_commit_oid: str
    expected_diff_digest: str | None
    settled_at_ms: int

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunSettleRequest,
        scope: ForgeWorkspaceScopeDict,
        actor: ForgeSessionActorDto,
    ) -> ForgeDagRunSettleCommandDto:
        """Build the settlement command from the validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
            actor: Authenticated actor DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(
            scope=scope,
            activity_id=request.activity_id,
            actor=actor.to_dict(),
            coordinator_agent_id=request.coordinator_agent_id,
            dag_run_id=request.dag_run_id,
            settlement_id=request.settlement_id,
            converged_commit_oid=request.converged_commit_oid,
            expected_diff_digest=request.expected_diff_digest,
            settled_at_ms=request.settled_at_ms,
        )
        return result

    def to_dict(self) -> ForgeDagRunSettlePayloadDict:
        """Serialize the settlement payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.settle` payload dictionary.
        """
        result: ForgeDagRunSettlePayloadDict = ForgeDagRunSettlePayloadDict(
            scope=self.scope,
            activity_id=str(self.activity_id) if self.activity_id is not None else None,
            actor=self.actor,
            coordinator_agent_id=str(self.coordinator_agent_id),
            dag_run_id=str(self.dag_run_id),
            settlement_id=str(self.settlement_id),
            converged_commit_oid=self.converged_commit_oid,
            expected_diff_digest=self.expected_diff_digest,
            settled_at_ms=self.settled_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettlementGetCommandDto:
    """Immutable command body reading one DAG-run settlement projection."""

    scope: ForgeWorkspaceScopeDict
    dag_run_id: UUID

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunSettlementGetRequest,
        scope: ForgeWorkspaceScopeDict,
    ) -> ForgeDagRunSettlementGetCommandDto:
        """Build the settlement lookup command from its validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(scope=scope, dag_run_id=request.dag_run_id)
        return result

    def to_dict(self) -> ForgeDagRunSettlementGetPayloadDict:
        """Serialize the settlement lookup payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.settlement_get` payload dictionary.
        """
        result: ForgeDagRunSettlementGetPayloadDict = ForgeDagRunSettlementGetPayloadDict(
            scope=self.scope,
            dag_run_id=str(self.dag_run_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunPurgeCommandDto:
    """Immutable command body purging one DAG-run workspace projection."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: UUID

    @classmethod
    def from_request(
        cls,
        request: ForgeDagRunPurgeRequest,
        scope: ForgeWorkspaceScopeDict,
        actor: ForgeSessionActorDto,
    ) -> ForgeDagRunPurgeCommandDto:
        """Build the purge command from its validated schema.

        Args:
            request: Validated Gateway request schema.
            scope: Serialized Forge scope DTO.
            actor: Authenticated actor DTO.
        Return:
            Typed command DTO for the Forge operation payload.
        """
        result = cls(scope=scope, actor=actor.to_dict(), dag_run_id=request.dag_run_id)
        return result

    def to_dict(self) -> ForgeDagRunPurgePayloadDict:
        """Serialize the purge payload using exact Forge keys.

        Args:
            None.
        Return:
            Closed `dag_run.purge` payload dictionary.
        """
        result: ForgeDagRunPurgePayloadDict = ForgeDagRunPurgePayloadDict(
            scope=self.scope,
            actor=self.actor,
            dag_run_id=str(self.dag_run_id),
        )
        return result
