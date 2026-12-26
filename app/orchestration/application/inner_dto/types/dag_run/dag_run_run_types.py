"""Closed wire dictionaries owned by the corresponding internal DAG-run DTOs."""

from typing import NotRequired

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunAcceptanceCriterionDict,
    DagRunDict,
    DagRunMemberDict,
    DagRunMemberIdentityRequestDict,
    DagRunVerdictDict,
    DagRunVerificationPanelDict,
)
from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    PrincipalIdentityResultDict,
)
from app.orchestration.schema.types.dag_run_types import DagRunUInt8
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunTerminalDispositionEnum,
    DagSettlementModeEnum,
    EscalationLifecycleStatusEnum,
    SettlementQualityEnum,
)


class CreateDagRunRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase source command for creating a DAG run."""

    requestId: str
    title: str
    maxMembers: UInt32
    maxSpawnDepth: DagRunUInt8
    maxTotalTurns: UInt64
    requiredVerifierQuorum: UInt32
    baselineCommitOid: str
    baselineTreeBlake3Hex: str
    scope: NotRequired[WorkspaceQueryScopeDict]
    excludedModels: NotRequired[list[str]]
    staffingPolicy: NotRequired[str]


class ForgeCreateDagRunRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command for creating a DAG run from Forge state."""

    requestId: str
    title: str
    maxMembers: UInt32
    maxSpawnDepth: DagRunUInt8
    maxTotalTurns: UInt64
    requiredVerifierQuorum: UInt32
    scope: WorkspaceQueryScopeDict
    forgeSessionId: str
    baselineMemberId: str
    excludedModels: NotRequired[list[str]]
    staffingPolicy: NotRequired[str]


class AddDagRunMemberRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase source command for adding a DAG-run member."""

    memberId: str
    rosterName: str
    roleKind: str
    parentMemberId: NotRequired[str]
    workspaceMode: str
    worktreePath: NotRequired[str]
    identity: DagRunMemberIdentityRequestDict


class KillDagRunMemberRequestDict(TypedDict, total=True, closed=True):
    """Required empty JSON request body for a DAG-run member kill."""


class CreateDagRunResponseDict(TypedDict, total=True, closed=True):
    """Typed run creation result."""

    run: DagRunDict


class ForgeCreateDagRunResponseDict(TypedDict, total=True, closed=True):
    """Typed Forge-backed create result with its authenticated creator."""

    run: DagRunDict
    principal: PrincipalIdentityResultDict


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
    activeEscalation: DagRunEscalationDict | None


class KillDagRunMemberResponseDict(TypedDict, total=True, closed=True):
    """Complete typed result listing killed members."""

    killedMembers: list[DagRunMemberDict]


class DeleteDagRunResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase DAG-run hard-delete receipt dictionary."""

    workspaceId: str
    dagRunId: str
    deleted: bool
