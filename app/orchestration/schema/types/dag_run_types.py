"""DAG-run wire aliases with exact source enum input spellings."""

from collections.abc import Mapping
from enum import StrEnum
from functools import partial
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field, JsonValue

from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS,
    DagRunAcceptanceCriterionStatusEnum,
    DagRunCircuitTrippedKindEnum,
    DagRunConvergenceTargetEnum,
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunEventAuthorKindEnum,
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
    DagRunMemberStateEnum,
    DagRunPanelSeatKindEnum,
    DagRunReviewerVerdictEnum,
    DagRunRoleKindEnum,
    DagRunStateEnum,
    DagRunTaskLaneEnum,
    DagRunTerminalDispositionEnum,
    DagRunVerdictOutcomeEnum,
    DagRunVerifierOutcomeEnum,
    DagRunWorkspaceModeEnum,
    DagSettlementModeEnum,
    EscalationLifecycleStatusEnum,
    SeatCriticalityEnum,
    SettlementQualityEnum,
    SettlementQualityReasonEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import (
    UInt8,
    UInt32,
    UInt64,
    WireUUID,
    parse_wire_enum,
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)

type DagRunUUID = WireUUID
type DagRunUInt8 = UInt8
type DagRunRevision = Annotated[UInt64, Field(ge=1)]
type DagRunSnapshotAttempt = Annotated[UInt32, Field(ge=1)]

type DagRunState = Annotated[
    DagRunStateEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunStateEnum)),
]
type DagRunRoleKind = Annotated[
    DagRunRoleKindEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunRoleKindEnum)),
]
type DagRunWorkspaceMode = Annotated[
    DagRunWorkspaceModeEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunWorkspaceModeEnum)),
]
type DagRunMemberState = Annotated[
    DagRunMemberStateEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunMemberStateEnum)),
]
type DagRunEventAuthorKind = Annotated[
    DagRunEventAuthorKindEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunEventAuthorKindEnum)),
]
type DagRunPanelSeatKind = Annotated[
    DagRunPanelSeatKindEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunPanelSeatKindEnum)),
]
type DagRunVerdictOutcome = Annotated[
    DagRunVerdictOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunVerdictOutcomeEnum)),
]
type DagRunExecutionStyle = Annotated[
    DagRunExecutionStyleEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunExecutionStyleEnum)),
]
type DagRunDriverStatus = Annotated[
    DagRunDriverStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunDriverStatusEnum)),
]
type DagRunTerminalDisposition = Annotated[
    DagRunTerminalDispositionEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunTerminalDispositionEnum)),
]
type DagRunLaunchSlotRole = Annotated[
    DagRunLaunchSlotRoleEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunLaunchSlotRoleEnum)),
]
type DagRunLaunchSlotProvider = Annotated[
    DagRunLaunchSlotProviderEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunLaunchSlotProviderEnum)),
]
type DagRunCoordinatorProvider = Annotated[
    CliEngineEnum,
    BeforeValidator(partial(parse_wire_enum, CliEngineEnum)),
]
type DagRunExecutionPlanKind = Annotated[
    ExecutionPlanKindEnum,
    BeforeValidator(partial(parse_wire_enum, ExecutionPlanKindEnum)),
]
type DagRunStaffingPolicyKind = Annotated[
    StaffingPolicyKindEnum,
    BeforeValidator(partial(parse_wire_enum, StaffingPolicyKindEnum)),
]
type DagRunAcceptanceCriterionStatus = Annotated[
    DagRunAcceptanceCriterionStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunAcceptanceCriterionStatusEnum)),
]
type DagRunTaskLane = Annotated[
    DagRunTaskLaneEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunTaskLaneEnum)),
]
type DagRunReviewerVerdict = Annotated[
    DagRunReviewerVerdictEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunReviewerVerdictEnum)),
]
type DagRunVerifierOutcome = Annotated[
    DagRunVerifierOutcomeEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunVerifierOutcomeEnum)),
]
type DagRunCircuitTrippedKind = Annotated[
    DagRunCircuitTrippedKindEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunCircuitTrippedKindEnum)),
]
type DagSettlementMode = Annotated[
    DagSettlementModeEnum,
    BeforeValidator(partial(parse_wire_enum, DagSettlementModeEnum)),
]
type SeatCriticality = Annotated[
    SeatCriticalityEnum,
    BeforeValidator(partial(parse_wire_enum, SeatCriticalityEnum)),
]
type SettlementQuality = Annotated[
    SettlementQualityEnum,
    BeforeValidator(partial(parse_wire_enum, SettlementQualityEnum)),
]
type SettlementQualityReason = Annotated[
    SettlementQualityReasonEnum,
    BeforeValidator(partial(parse_wire_enum, SettlementQualityReasonEnum)),
]
type DagRunEscalationReasonCode = Annotated[
    DagRunEscalationReasonCodeEnum,
    BeforeValidator(partial(parse_wire_enum, DagRunEscalationReasonCodeEnum)),
]
type EscalationLifecycleStatus = Annotated[
    EscalationLifecycleStatusEnum,
    BeforeValidator(partial(parse_wire_enum, EscalationLifecycleStatusEnum)),
]


def parse_non_zero_digest_hex(value: str | JsonValue) -> str:
    """Validate a source 64-character lowercase nonzero digest.

    Args:
        value: Source digest JSON value.
    Return:
        Exact validated source digest string.
    """
    if not isinstance(value, str):
        raise ValueError("DAG-run digest must be a string")
    if len(value) != 64:
        raise ValueError("DAG-run digest must contain 64 hexadecimal characters")
    if not all(character in "0123456789abcdef" for character in value):
        raise ValueError("DAG-run digest must use lowercase hexadecimal")
    if not any(character != "0" for character in value):
        raise ValueError("DAG-run digest must be nonzero")
    result = value
    return result


type NonZeroDigestHex = Annotated[str, BeforeValidator(parse_non_zero_digest_hex)]


def _parse_aliased_enum[EnumT: StrEnum](
    aliases: Mapping[str, EnumT],
    label: str,
    value: EnumT | JsonValue,
) -> EnumT:
    """Parse exact source enum spellings using an explicit closed alias table.

    Args:
        aliases: Closed spelling-to-enum lookup owned by this DAG-run field.
        label: Human-readable field label for validation errors.
        value: Source JSON string or already validated enum.
    Return:
        Canonical DAG-run enum member.
    """
    if not isinstance(value, str):
        raise ValueError(f"{label} requires a source string")
    result = aliases.get(value)
    if result is None:
        raise ValueError(f"{label} spelling is not accepted by the source")
    return result


_ROLE_KIND_ALIASES: dict[str, DagRunRoleKindEnum] = {
    "coordinator": DagRunRoleKindEnum.COORDINATOR,
    "COORDINATOR": DagRunRoleKindEnum.COORDINATOR,
    "researcher": DagRunRoleKindEnum.RESEARCHER,
    "RESEARCHER": DagRunRoleKindEnum.RESEARCHER,
    "worker": DagRunRoleKindEnum.WORKER,
    "WORKER": DagRunRoleKindEnum.WORKER,
    "helper": DagRunRoleKindEnum.HELPER,
    "HELPER": DagRunRoleKindEnum.HELPER,
    "reviewer": DagRunRoleKindEnum.REVIEWER,
    "REVIEWER": DagRunRoleKindEnum.REVIEWER,
    "verifier": DagRunRoleKindEnum.VERIFIER,
    "VERIFIER": DagRunRoleKindEnum.VERIFIER,
    "synthesizer": DagRunRoleKindEnum.SYNTHESIZER,
    "SYNTHESIZER": DagRunRoleKindEnum.SYNTHESIZER,
    "monitor": DagRunRoleKindEnum.MONITOR,
    "MONITOR": DagRunRoleKindEnum.MONITOR,
}
_WORKSPACE_MODE_ALIASES: dict[str, DagRunWorkspaceModeEnum] = {
    "inherit": DagRunWorkspaceModeEnum.INHERIT,
    "INHERIT": DagRunWorkspaceModeEnum.INHERIT,
    "share": DagRunWorkspaceModeEnum.SHARE,
    "SHARE": DagRunWorkspaceModeEnum.SHARE,
    "branch": DagRunWorkspaceModeEnum.BRANCH,
    "BRANCH": DagRunWorkspaceModeEnum.BRANCH,
}
_CONVERGENCE_TARGET_ALIASES: dict[str, DagRunConvergenceTargetEnum] = {
    "candidate_ready": DagRunConvergenceTargetEnum.CANDIDATE_READY,
    "candidateReady": DagRunConvergenceTargetEnum.CANDIDATE_READY,
    "CANDIDATE_READY": DagRunConvergenceTargetEnum.CANDIDATE_READY,
    "settled": DagRunConvergenceTargetEnum.SETTLED,
    "SETTLED": DagRunConvergenceTargetEnum.SETTLED,
}
_VERDICT_OUTCOME_ALIASES: dict[str, DagRunVerdictOutcomeEnum] = {
    "accepted": DagRunVerdictOutcomeEnum.ACCEPTED,
    "ACCEPTED": DagRunVerdictOutcomeEnum.ACCEPTED,
    "rejected": DagRunVerdictOutcomeEnum.REJECTED,
    "REJECTED": DagRunVerdictOutcomeEnum.REJECTED,
    "needs_changes": DagRunVerdictOutcomeEnum.NEEDS_CHANGES,
    "needsChanges": DagRunVerdictOutcomeEnum.NEEDS_CHANGES,
    "NEEDS_CHANGES": DagRunVerdictOutcomeEnum.NEEDS_CHANGES,
}
_APPROVAL_MODE_ALIASES: dict[str, ConsoleChatApprovalModeEnum] = {
    "read-only": ConsoleChatApprovalModeEnum.READ_ONLY,
    "ask_for_approval": ConsoleChatApprovalModeEnum.READ_ONLY,
    "workspace-write": ConsoleChatApprovalModeEnum.WORKSPACE_WRITE,
    "approve_for_me": ConsoleChatApprovalModeEnum.WORKSPACE_WRITE,
    "full-access": ConsoleChatApprovalModeEnum.FULL_ACCESS,
    "full_access": ConsoleChatApprovalModeEnum.FULL_ACCESS,
}


def parse_canonical_dag_run_uuid(value: UUID | JsonValue) -> UUID:
    """Parse a source UUID while requiring canonical lowercase hyphenated text.

    Args:
        value: UUID object or source JSON UUID string.
    Return:
        Parsed canonical UUID.
    """
    parsed = parse_wire_uuid(value=value)
    if isinstance(value, str) and str(parsed) != value:
        raise ValueError("DAG-run identity must use canonical lowercase UUID text")
    result = parsed
    return result


def parse_dag_run_commit_oid_input(value: str | JsonValue) -> str:
    """Validate source Git commit OID spelling without changing request text.

    Args:
        value: Source commit OID JSON value.
    Return:
        Original source string after validating its trimmed lowercase form.
    """
    if not isinstance(value, str):
        raise ValueError("DAG-run commit OID must be a string")
    normalized = value.strip()
    if not 40 <= len(normalized) <= 64:
        raise ValueError("DAG-run commit OID length is outside the source range")
    if not all(character in "0123456789abcdefABCDEF" for character in normalized):
        raise ValueError("DAG-run commit OID must use hexadecimal characters")
    result = value
    return result


type DagRunAcceptanceCriterionId = Annotated[
    str,
    Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$"),
]
type DagRunAcceptanceCriterionText = Annotated[
    str,
    Field(min_length=1, max_length=MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS),
    AfterValidator(
        partial(reject_control_chars, allow_newlines=False, label="Acceptance criterion text")
    ),
]

type CanonicalDagRunUUID = Annotated[UUID, BeforeValidator(parse_canonical_dag_run_uuid)]
type NonNilDagRunUUID = Annotated[CanonicalDagRunUUID, AfterValidator(require_non_nil_uuid)]
type NonNilCanonicalDagRunUUID = NonNilDagRunUUID
type DagRunCommitOid = Annotated[str, BeforeValidator(parse_dag_run_commit_oid_input)]

type DagRunRoleKindInput = Annotated[
    DagRunRoleKindEnum,
    BeforeValidator(partial(_parse_aliased_enum, _ROLE_KIND_ALIASES, "DAG-run role kind")),
]
type DagRunWorkspaceModeInput = Annotated[
    DagRunWorkspaceModeEnum,
    BeforeValidator(
        partial(_parse_aliased_enum, _WORKSPACE_MODE_ALIASES, "DAG-run workspace mode")
    ),
]
type DagRunVerdictOutcomeInput = Annotated[
    DagRunVerdictOutcomeEnum,
    BeforeValidator(
        partial(_parse_aliased_enum, _VERDICT_OUTCOME_ALIASES, "DAG-run verdict outcome")
    ),
]
type DagRunConvergenceTargetInput = Annotated[
    DagRunConvergenceTargetEnum,
    BeforeValidator(
        partial(_parse_aliased_enum, _CONVERGENCE_TARGET_ALIASES, "DAG-run convergence target")
    ),
]
type DagRunApprovalModeInput = Annotated[
    ConsoleChatApprovalModeEnum,
    BeforeValidator(partial(_parse_aliased_enum, _APPROVAL_MODE_ALIASES, "DAG-run approval mode")),
]
type DagRunMcpTransport = Annotated[
    McpRegistryTransportEnum,
    BeforeValidator(partial(parse_wire_enum, McpRegistryTransportEnum)),
]
type DagRunMcpAccessClass = Annotated[
    McpAccessClassEnum,
    BeforeValidator(partial(parse_wire_enum, McpAccessClassEnum)),
]
type NonBlankDagRunDriverText = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="DAG-run driver field")),
]
type NonBlankDagRunTitle = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="DAG-run title")),
]
type NonBlankDagRunRosterName = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="DAG-run member roster name")),
]
