"""Closed wire dictionaries owned by the corresponding internal DAG-run DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunAcceptanceCriterionDict,
    DagRunDict,
    DagRunMemberDict,
    DagRunVerdictDict,
    DagRunVerificationPanelDict,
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


class DagRunListResponseDict(TypedDict, total=True, closed=True):
    """Typed list of canonical DAG-run records."""

    runs: list[DagRunDict]


class DagRunEscalationDict(TypedDict, total=True, closed=True):
    """Typed persistent escalation projection carried on inspection snapshots."""

    escalationId: str
    reasonCode: DagRunEscalationReasonCodeEnum
    lifecycleStatus: EscalationLifecycleStatusEnum
    summary: str
    failedMemberIds: list[str]
    openedAtMs: int
    resolvedAtMs: int | None
    resolvedBy: str | None


class DagRunInspectionResponseDict(TypedDict, total=True, closed=True):
    """Complete typed inspection snapshot for one DAG run."""

    run: DagRunDict
    members: list[DagRunMemberDict]
    verificationPanel: DagRunVerificationPanelDict | None
    verdicts: list[DagRunVerdictDict]
    driverStatus: DagRunDriverStatusEnum | None
    terminalDisposition: DagRunTerminalDispositionEnum | None
    terminalSummary: str | None
    acceptanceCriteria: list[DagRunAcceptanceCriterionDict]
    settlementMode: DagSettlementModeEnum | None
    settlementQuality: SettlementQualityEnum | None
    settlementQualityReason: SettlementQualityReasonEnum | None
    activeEscalation: DagRunEscalationDict | None


class DeleteDagRunResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase DAG-run hard-delete receipt dictionary."""

    workspaceId: str
    dagRunId: str
    deleted: bool
