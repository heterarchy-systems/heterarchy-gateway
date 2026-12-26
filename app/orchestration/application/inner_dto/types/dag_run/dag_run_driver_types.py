"""Closed wire dictionaries owned by the autonomous DAG-run driver DTOs."""

from typing import NotRequired

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunDict,
    DagRunMemberDict,
)
from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPermissionsDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunTerminalDispositionEnum,
)


class LaunchDagRunAgentSlotRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase wire slot specification for autonomous DAG-run launch."""

    role: str
    provider: str
    modelId: str
    effect: str
    allowSubagents: bool
    objective: NotRequired[str]
    personaSkillId: NotRequired[str]
    writeFiles: NotRequired[list[str]]
    seatCriticality: NotRequired[str]


class DagRunAcceptanceCriterionRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase acceptance criterion declared on autonomous DAG-run launch."""

    id: str
    text: str


class LaunchDagRunMcpServerRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase MCP server entry forwarded on autonomous DAG-run launch."""

    serverId: str
    transport: str
    accessClass: str
    command: NotRequired[str]
    args: NotRequired[list[str]]
    url: NotRequired[str]
    hasReadPin: NotRequired[bool]


class LaunchDagRunScopedRepositoryDict(TypedDict, total=True, closed=True):
    """One explicit repository root forwarded to Orchestration without path normalization."""

    root: str
    expectedHeadCommitOid: str
    untrackedPaths: NotRequired[list[str]]


class LaunchDagRunScopedSourceDict(TypedDict, total=True, closed=True):
    """Explicit repository roots and untracked inputs for a Forge-owned read-only baseline."""

    repositories: list[LaunchDagRunScopedRepositoryDict]


class LaunchAutonomousDagRunRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration DAG-run launch."""

    requestId: str
    prompt: str
    count: UInt32
    coordinatorProvider: str
    coordinatorModelId: str
    coordinatorEffect: str
    defaultWorktreePath: str
    title: NotRequired[str]
    executionStyle: NotRequired[str]
    executionPlan: NotRequired[str]
    staffingPolicy: NotRequired[str]
    agentSlots: NotRequired[list[LaunchDagRunAgentSlotRequestDict]]
    excludedModels: NotRequired[list[str]]
    approvalMode: NotRequired[str]
    permissions: NotRequired[ExecutionPermissionsDict]
    scope: NotRequired[WorkspaceQueryScopeDict]
    forgeSessionId: NotRequired[str]
    participantId: NotRequired[str]
    startFromWaveIndex: NotRequired[UInt32]
    priorWaveContext: NotRequired[str]
    reusedRosterNames: NotRequired[list[str]]
    teamId: NotRequired[str]
    organizationId: NotRequired[str]
    acceptanceCriteria: NotRequired[list[DagRunAcceptanceCriterionRequestDict]]
    captureBaseline: NotRequired[bool]
    taskLane: NotRequired[str]
    mcpServers: NotRequired[list[LaunchDagRunMcpServerRequestDict]]
    settlementMode: NotRequired[str]
    ceoFullDelegation: NotRequired[bool]
    allowDegradedCeoSettlement: NotRequired[bool]
    scopedSource: NotRequired[LaunchDagRunScopedSourceDict]


class PauseAutonomousDagRunRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration DAG-run pause."""

    requestId: NotRequired[str]


class ResumeAutonomousDagRunRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration DAG-run resume."""

    requestId: str
    defaultWorktreePath: str
    approvalMode: NotRequired[str]
    permissions: NotRequired[ExecutionPermissionsDict]
    excludedModels: NotRequired[list[str]]
    forgeSessionId: NotRequired[str]


class LaunchAutonomousDagRunResponseDict(TypedDict, total=True, closed=True):
    """Typed autonomous DAG-run launch result returned by Orchestration."""

    run: DagRunDict
    members: list[DagRunMemberDict]
    driverStatus: DagRunDriverStatusEnum
    replayed: bool


class DagRunDriverControlResponseDict(TypedDict, total=True, closed=True):
    """Typed autonomous DAG-run pause or resume control result."""

    run: DagRunDict
    members: list[DagRunMemberDict]
    driverStatus: DagRunDriverStatusEnum
    terminalDisposition: DagRunTerminalDispositionEnum | None
    terminalSummary: str | None
