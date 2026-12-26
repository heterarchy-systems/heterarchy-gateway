"""Immutable command and result DTOs for Orchestration DAG-run operations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunAcceptanceCriterionDto,
    DagRunDto,
    DagRunMemberDto,
    DagRunMemberIdentityDto,
    DagRunVerdictDto,
    DagRunVerificationPanelDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    PrincipalIdentityDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    AddDagRunMemberRequestDict,
    CreateDagRunRequestDict,
    CreateDagRunResponseDict,
    DagRunEscalationDict,
    DagRunInspectionResponseDict,
    DagRunListResponseDict,
    DeleteDagRunResponseDict,
    ForgeCreateDagRunRequestDict,
    ForgeCreateDagRunResponseDict,
    KillDagRunMemberRequestDict,
    KillDagRunMemberResponseDict,
)
from app.orchestration.schema.types.dag_run_types import DagRunUInt8
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.filter_module.orchestration_filter import (
    AddDagRunMemberOptionalFilter,
    CreateDagRunOptionalFilter,
    ForgeCreateDagRunOptionalFilter,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunRoleKindEnum,
    DagRunTerminalDispositionEnum,
    DagRunWorkspaceModeEnum,
    DagSettlementModeEnum,
    EscalationLifecycleStatusEnum,
    SettlementQualityEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    StaffingPolicyKindEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import validate_json_object

_CREATE_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(CreateDagRunRequestDict)
_FORGE_CREATE_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(ForgeCreateDagRunRequestDict)
_ADD_DAG_RUN_MEMBER_REQUEST_ADAPTER = TypeAdapter(AddDagRunMemberRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateDagRunCommandDto:
    """Immutable source request for creating or replaying one DAG run."""

    request_id: UUID
    title: str
    max_members: UInt32
    max_spawn_depth: DagRunUInt8
    max_total_turns: UInt64
    required_verifier_quorum: UInt32
    baseline_commit_oid: str
    baseline_tree_blake3_hex: str
    scope: WorkspaceQueryScopeDto | None
    excluded_models: tuple[str, ...]
    staffing_policy: StaffingPolicyKindEnum | None

    def to_dict(self) -> CreateDagRunRequestDict:
        """Serialize the complete source DAG-run command.

        Args:
            None.
        Return:
            CamelCase run request with optional fields omitted when absent.
        """
        base = CreateDagRunRequestDict(
            requestId=str(self.request_id),
            title=self.title,
            maxMembers=self.max_members,
            maxSpawnDepth=self.max_spawn_depth,
            maxTotalTurns=self.max_total_turns,
            requiredVerifierQuorum=self.required_verifier_quorum,
            baselineCommitOid=self.baseline_commit_oid,
            baselineTreeBlake3Hex=self.baseline_tree_blake3_hex,
        )
        scope_payload: JsonObject | None = (
            validate_json_object(value=self.scope.to_dict()) if self.scope is not None else None
        )
        optional_fields = CreateDagRunOptionalFilter(
            scope=scope_payload,
            excluded_models=list(self.excluded_models) if self.excluded_models else None,
            staffing_policy=self.staffing_policy,
        ).to_body()
        result = _CREATE_DAG_RUN_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCreateDagRunCommandDto:
    """Immutable command for creating a DAG run from Forge state."""

    request_id: UUID
    title: str
    max_members: UInt32
    max_spawn_depth: DagRunUInt8
    max_total_turns: UInt64
    required_verifier_quorum: UInt32
    scope: WorkspaceQueryScopeDto
    forge_session_id: UUID
    baseline_member_id: UUID
    excluded_models: tuple[str, ...]
    staffing_policy: StaffingPolicyKindEnum | None

    def to_dict(self) -> ForgeCreateDagRunRequestDict:
        """Serialize the complete Forge-backed command using source wire keys.

        Args:
            None.
        Return:
            Complete camelCase Forge-backed DAG-run creation request.
        """
        base = ForgeCreateDagRunRequestDict(
            requestId=str(self.request_id),
            title=self.title,
            maxMembers=self.max_members,
            maxSpawnDepth=self.max_spawn_depth,
            maxTotalTurns=self.max_total_turns,
            requiredVerifierQuorum=self.required_verifier_quorum,
            scope=self.scope.to_dict(),
            forgeSessionId=str(self.forge_session_id),
            baselineMemberId=str(self.baseline_member_id),
        )
        optional_fields = ForgeCreateDagRunOptionalFilter(
            excluded_models=list(self.excluded_models) if self.excluded_models else None,
            staffing_policy=self.staffing_policy,
        ).to_body()
        result = _FORGE_CREATE_DAG_RUN_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class AddDagRunMemberCommandDto:
    """Immutable source request for adding one DAG-run roster member."""

    member_id: UUID
    roster_name: str
    role_kind: DagRunRoleKindEnum
    parent_member_id: UUID | None
    workspace_mode: DagRunWorkspaceModeEnum
    worktree_path: str | None
    identity: DagRunMemberIdentityDto

    def to_dict(self) -> AddDagRunMemberRequestDict:
        """Serialize the complete source member command.

        Args:
            None.
        Return:
            CamelCase member request omitting unset optional keys.
        """
        base = AddDagRunMemberRequestDict(
            memberId=str(self.member_id),
            rosterName=self.roster_name,
            roleKind=self.role_kind.value,
            workspaceMode=self.workspace_mode.value,
            identity=self.identity.to_request_dict(),
        )
        optional_fields = AddDagRunMemberOptionalFilter(
            parent_member_id=self.parent_member_id,
            worktree_path=self.worktree_path,
        ).to_body()
        result = _ADD_DAG_RUN_MEMBER_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class KillDagRunMemberCommandDto:
    """Immutable empty source request for killing one DAG-run member."""

    def to_dict(self) -> KillDagRunMemberRequestDict:
        """Serialize the required empty source request body.

        Args:
            None.
        Return:
            Closed empty JSON object.
        """
        result = KillDagRunMemberRequestDict()
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateDagRunInnerDto:
    """Immutable DAG-run create and exact replay result."""

    run: DagRunDto

    def to_dict(self) -> CreateDagRunResponseDict:
        """Serialize the typed run result.

        Args:
            None.
        Return:
            Complete create response dictionary.
        """
        result = CreateDagRunResponseDict(run=self.run.to_dict())
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCreateDagRunInnerDto:
    """Immutable Forge-backed DAG-run creation result and authenticated principal."""

    run: DagRunDto
    principal: PrincipalIdentityDto

    def to_dict(self) -> ForgeCreateDagRunResponseDict:
        """Serialize the Forge-backed run and creator identity.

        Args:
            None.
        Return:
            Complete typed Forge-backed run creation result.
        """
        result = ForgeCreateDagRunResponseDict(
            run=self.run.to_dict(),
            principal=self.principal.to_schema_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunListInnerDto:
    """Immutable list result containing canonical DAG-run records."""

    runs: tuple[DagRunDto, ...]

    def to_dict(self) -> DagRunListResponseDict:
        """Serialize all typed run records in source order.

        Args:
            None.
        Return:
            Complete run list response dictionary.
        """
        result = DagRunListResponseDict(runs=[run.to_dict() for run in self.runs])
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunEscalationDto:
    """Immutable persistent escalation projection carried on inspection snapshots."""

    escalation_id: UUID
    reason_code: DagRunEscalationReasonCodeEnum
    lifecycle_status: EscalationLifecycleStatusEnum
    summary: str
    failed_member_ids: tuple[UUID, ...]
    opened_at_ms: int
    resolved_at_ms: int | None
    resolved_by: str | None

    def to_dict(self) -> DagRunEscalationDict:
        """Serialize one canonical DAG-run escalation record.

        Args:
            None.
        Return:
            Complete typed camelCase escalation dictionary.
        """
        result = DagRunEscalationDict(
            escalationId=str(self.escalation_id),
            reasonCode=self.reason_code,
            lifecycleStatus=self.lifecycle_status,
            summary=self.summary,
            failedMemberIds=[str(member_id) for member_id in self.failed_member_ids],
            openedAtMs=self.opened_at_ms,
            resolvedAtMs=self.resolved_at_ms,
            resolvedBy=self.resolved_by,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunInspectionInnerDto:
    """Immutable full inspection snapshot for one DAG run."""

    run: DagRunDto
    members: tuple[DagRunMemberDto, ...]
    verification_panel: DagRunVerificationPanelDto | None
    verdicts: tuple[DagRunVerdictDto, ...]
    driver_status: DagRunDriverStatusEnum | None
    terminal_disposition: DagRunTerminalDispositionEnum | None
    terminal_summary: str | None
    acceptance_criteria: tuple[DagRunAcceptanceCriterionDto, ...]
    settlement_mode: DagSettlementModeEnum | None
    settlement_quality: SettlementQualityEnum | None
    active_escalation: DagRunEscalationDto | None

    def to_dict(self) -> DagRunInspectionResponseDict:
        """Serialize each typed inspection record in source order.

        Args:
            None.
        Return:
            Complete inspection response dictionary.
        """
        panel = self.verification_panel.to_dict() if self.verification_panel is not None else None
        escalation = (
            self.active_escalation.to_dict() if self.active_escalation is not None else None
        )
        result = DagRunInspectionResponseDict(
            run=self.run.to_dict(),
            members=[member.to_dict() for member in self.members],
            verificationPanel=panel,
            verdicts=[verdict.to_dict() for verdict in self.verdicts],
            driverStatus=self.driver_status,
            terminalDisposition=self.terminal_disposition,
            terminalSummary=self.terminal_summary,
            acceptanceCriteria=[criterion.to_dict() for criterion in self.acceptance_criteria],
            settlementMode=self.settlement_mode,
            settlementQuality=self.settlement_quality,
            activeEscalation=escalation,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class KillDagRunMemberInnerDto:
    """Immutable result listing the killed target and descendant members."""

    killed_members: tuple[DagRunMemberDto, ...]

    def to_dict(self) -> KillDagRunMemberResponseDict:
        """Serialize all killed members in source order.

        Args:
            None.
        Return:
            Typed kill response dictionary.
        """
        result = KillDagRunMemberResponseDict(
            killedMembers=[member.to_dict() for member in self.killed_members]
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DeleteDagRunInnerDto:
    """Immutable authoritative DAG-run hard-delete receipt."""

    workspace_id: UUID
    dag_run_id: UUID
    deleted: bool

    def to_dict(self) -> DeleteDagRunResponseDict:
        """Serialize the DAG-run hard-delete receipt in camelCase wire form.

        Args:
            None.
        Return:
            Complete camelCase DAG-run delete receipt dictionary.
        """
        result = DeleteDagRunResponseDict(
            workspaceId=str(self.workspace_id),
            dagRunId=str(self.dag_run_id),
            deleted=self.deleted,
        )
        return result
