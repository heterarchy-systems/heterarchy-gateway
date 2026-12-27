"""Immutable command and result DTOs for Orchestration DAG-run operations."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunAcceptanceCriterionDto,
    DagRunDto,
    DagRunMemberDto,
    DagRunVerdictDto,
    DagRunVerificationPanelDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunEscalationDict,
    DagRunInspectionResponseDict,
    DagRunListResponseDict,
    DeleteDagRunResponseDict,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunTerminalDispositionEnum,
    DagSettlementModeEnum,
    EscalationLifecycleStatusEnum,
    SettlementQualityEnum,
    SettlementQualityReasonEnum,
)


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
    settlement_quality_reason: SettlementQualityReasonEnum | None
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
            settlementQualityReason=self.settlement_quality_reason,
            activeEscalation=escalation,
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
