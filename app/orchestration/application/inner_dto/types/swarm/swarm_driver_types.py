"""Closed wire dictionaries owned by the autonomous Swarm driver DTOs."""

from typing import NotRequired

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPermissionsDict,
)
from app.orchestration.application.inner_dto.types.swarm.swarm_state_types import (
    SwarmChannelDict,
    SwarmMemberDict,
    SwarmRunDict,
    SwarmRunModeRequestDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmTerminalDispositionEnum,
)


class LaunchSwarmAgentSlotRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase wire slot specification for autonomous Swarm launch."""

    role: str
    provider: str
    modelId: str
    effect: str
    allowSubagents: bool
    objective: NotRequired[str]
    writeFiles: NotRequired[list[str]]


class LaunchAutonomousSwarmRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration Swarm launch."""

    requestId: str
    prompt: str
    mode: SwarmRunModeRequestDict
    count: UInt32
    coordinatorProvider: str
    coordinatorModelId: str
    coordinatorEffect: str
    defaultWorktreePath: str
    title: NotRequired[str]
    executionStyle: NotRequired[str]
    agentSlots: NotRequired[list[LaunchSwarmAgentSlotRequestDict]]
    excludedModels: NotRequired[list[str]]
    approvalMode: NotRequired[str]
    permissions: NotRequired[ExecutionPermissionsDict]
    scope: NotRequired[WorkspaceQueryScopeDict]
    forgeSessionId: NotRequired[str]
    participantId: NotRequired[str]
    startFromWaveIndex: NotRequired[UInt32]
    priorWaveContext: NotRequired[str]
    reusedRosterNames: NotRequired[list[str]]


class PauseAutonomousSwarmRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration Swarm pause."""

    requestId: NotRequired[str]


class ResumeAutonomousSwarmRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase command forwarded to Orchestration Swarm resume."""

    requestId: str
    defaultWorktreePath: str
    approvalMode: NotRequired[str]
    permissions: NotRequired[ExecutionPermissionsDict]
    excludedModels: NotRequired[list[str]]
    forgeSessionId: NotRequired[str]


class LaunchAutonomousSwarmResponseDict(TypedDict, total=True, closed=True):
    """Typed autonomous Swarm launch result returned by Orchestration."""

    run: SwarmRunDict
    mainChannel: SwarmChannelDict
    members: list[SwarmMemberDict]
    driverStatus: SwarmDriverStatusEnum
    replayed: bool


class SwarmDriverControlResponseDict(TypedDict, total=True, closed=True):
    """Typed autonomous Swarm pause or resume control result."""

    run: SwarmRunDict
    members: list[SwarmMemberDict]
    driverStatus: SwarmDriverStatusEnum
    terminalDisposition: SwarmTerminalDispositionEnum | None
    terminalSummary: str | None
