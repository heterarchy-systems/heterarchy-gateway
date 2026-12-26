"""Strict request and response contracts for Orchestration DAG-run operations."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_run_inner_dto import (
    AddDagRunMemberCommandDto,
    CreateDagRunCommandDto,
    ForgeCreateDagRunCommandDto,
    KillDagRunMemberCommandDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunMemberIdentityDto,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunAcceptanceCriterionSchema,
    DagRunMemberSchema,
    DagRunSchema,
    DagRunVerdictSchema,
    DagRunVerificationPanelSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionAuthorSchema,
    PrincipalIdentitySchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunCommitOid,
    DagRunDriverStatus,
    DagRunEscalationReasonCode,
    DagRunRoleKindInput,
    DagRunStaffingPolicyKind,
    DagRunTerminalDisposition,
    DagRunUInt8,
    DagRunUUID,
    DagRunWorkspaceModeInput,
    DagSettlementMode,
    EscalationLifecycleStatus,
    NonBlankDagRunRosterName,
    NonBlankDagRunTitle,
    NonNilCanonicalDagRunUUID,
    NonZeroDigestHex,
    SettlementQuality,
    parse_canonical_dag_run_uuid,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS,
    DagRunRoleKindEnum,
    DagRunWorkspaceModeEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum

MAX_DAG_RUN_MEMBERS = 12


def _normalize_create_optional_fields(
    value: JsonValue,
    *,
    include_scope: bool,
) -> JsonValue:
    """Populate explicit None for omitted optional fields on DAG-run creation.

    Args:
        value: Unvalidated JSON payload.
        include_scope: Whether `scope` is optional on this request schema.
    Return:
        Normalized payload ready for strict validation.
    """
    if not isinstance(value, dict):
        return value
    normalized = dict(value)
    if "excluded_models" in normalized and "excludedModels" not in normalized:
        normalized["excludedModels"] = normalized.pop("excluded_models")
    normalized.setdefault("excludedModels", None)
    normalized.setdefault("staffingPolicy", None)
    if include_scope:
        normalized.setdefault("scope", None)
    result: JsonValue = normalized
    return result


def _clean_excluded_models(values: list[str] | None) -> tuple[str, ...]:
    """Validate and deduplicate optional excluded model identifiers.

    Args:
        values: Optional list of excluded model identifiers.
    Return:
        Immutable tuple of trimmed non-blank excluded model identifiers.
    """
    if values is None:
        return ()
    cleaned: list[str] = []
    for item in values:
        trimmed = item.strip()
        if not trimmed:
            raise ValueError("Excluded model identifier must not be blank")
        if trimmed not in cleaned:
            cleaned.append(trimmed)
    result = tuple(cleaned)
    return result


def _validate_dag_run_principal_id(kind: PrincipalKindEnum, principal_id: str) -> None:
    """Apply Orchestration's principal identity discriminator rules.

    Args:
        kind: Validated source principal kind.
        principal_id: Original source principal ID string.
    Return:
        None.
    """
    if kind is PrincipalKindEnum.TRUSTED_STDIO and principal_id != "":
        raise ValueError("trusted_stdio principal ID must be empty")
    if (
        kind is not PrincipalKindEnum.TRUSTED_STDIO
        and parse_canonical_dag_run_uuid(value=principal_id).int == 0
    ):
        raise ValueError("DAG-run principal ID must be non-nil")


class DagRunPrincipalIdentityRequestSchema(PrincipalIdentitySchema):
    """Match source principal identity rules for DAG-run execution authors."""

    @model_validator(mode="after")
    def validate_principal_identity(self) -> Self:
        """Require empty trusted-stdio IDs or canonical non-nil token UUIDs.

        Args:
            None.
        Return:
            The validated principal identity.
        """
        _validate_dag_run_principal_id(kind=PrincipalKindEnum(self.kind), principal_id=self.id)
        result = self
        return result


class DagRunExecutionAuthorRequestSchema(ExecutionAuthorSchema):
    """Use canonical non-nil identities accepted by DAG-run source clients."""

    profile_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="profileId", description="Canonical non-nil Agent Profile UUID."),
    ]
    participant_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="participantId", description="Canonical non-nil Workspace participant UUID."),
    ]
    principal: Annotated[
        DagRunPrincipalIdentityRequestSchema,
        Field(description="Validated source principal identity."),
    ]


class CreateDagRunRequest(StrictSchemaModel):
    """Create or exactly replay a Graph DAG run."""

    request_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="requestId", description="Canonical non-nil request UUID."),
    ]
    title: Annotated[
        NonBlankDagRunTitle,
        Field(description="Nonblank display title for the DAG run.", min_length=1),
    ]
    max_members: Annotated[
        UInt32,
        Field(
            alias="maxMembers",
            description="Positive maximum roster size accepted by Orchestration (1..12).",
            gt=0,
            le=MAX_DAG_RUN_MEMBERS,
        ),
    ]
    max_spawn_depth: Annotated[
        DagRunUInt8,
        Field(alias="maxSpawnDepth", description="Maximum nested spawn depth."),
    ]
    max_total_turns: Annotated[
        UInt64,
        Field(alias="maxTotalTurns", description="Positive maximum total DAG-run turns.", gt=0),
    ]
    required_verifier_quorum: Annotated[
        UInt32,
        Field(
            alias="requiredVerifierQuorum",
            description="Positive required independent verifier quorum.",
            gt=0,
        ),
    ]
    baseline_commit_oid: Annotated[
        DagRunCommitOid,
        Field(alias="baselineCommitOid", description="Baseline Git commit object ID."),
    ]
    baseline_tree_blake3_hex: Annotated[
        NonZeroDigestHex,
        Field(alias="baselineTreeBlake3Hex", description="Baseline tree digest as hexadecimal."),
    ]
    scope: Annotated[
        WorkspaceQueryScopeSchema | None,
        Field(description="Optional operator-owned Workspace scope proof."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description="Optional model or family identifiers excluded from DAG-run routing.",
        ),
    ]
    staffing_policy: Annotated[
        DagRunStaffingPolicyKind | None,
        Field(
            alias="staffingPolicy",
            description="Optional canonical staffing policy kind (AUTO or MANUAL).",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional scope, excludedModels, or staffingPolicy is omitted.

        Args:
            value: Unvalidated request payload.
        Return:
            Normalized request payload.
        """
        result = _normalize_create_optional_fields(value=value, include_scope=True)
        return result

    @field_validator("excluded_models")
    @classmethod
    def validate_nonblank_excluded_models(cls, value: list[str] | None) -> list[str] | None:
        """Reject blank model identifiers in excludedModels.

        Args:
            value: Optional list of excluded model identifiers.
        Return:
            Validated list of excluded model identifiers or None.
        """
        _ = _clean_excluded_models(values=value)
        result = value
        return result

    def to_inner_dto(self) -> CreateDagRunCommandDto:
        """Convert the validated request into an immutable run command.

        Args:
            None.
        Return:
            Complete source-shaped DAG-run command.
        """
        scope = self.scope
        scope_dto = (
            WorkspaceQueryScopeDto(
                workspace_id=scope.workspace_id,
                location_id=scope.location_id,
                location_revision=scope.location_revision,
                workspace_revision=scope.workspace_revision,
                locator=scope.locator,
            )
            if scope is not None
            else None
        )
        staffing_policy = (
            StaffingPolicyKindEnum(self.staffing_policy)
            if self.staffing_policy is not None
            else None
        )
        result = CreateDagRunCommandDto(
            request_id=self.request_id,
            title=self.title,
            max_members=self.max_members,
            max_spawn_depth=self.max_spawn_depth,
            max_total_turns=self.max_total_turns,
            required_verifier_quorum=self.required_verifier_quorum,
            baseline_commit_oid=self.baseline_commit_oid,
            baseline_tree_blake3_hex=self.baseline_tree_blake3_hex,
            scope=scope_dto,
            excluded_models=_clean_excluded_models(values=self.excluded_models),
            staffing_policy=staffing_policy,
        )
        return result


class ForgeCreateDagRunRequest(StrictSchemaModel):
    """Create a DAG run from an operator-owned Forge baseline member."""

    request_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="requestId", description="Canonical non-nil request UUID."),
    ]
    title: Annotated[
        NonBlankDagRunTitle,
        Field(description="Nonblank display title for the DAG run.", min_length=1),
    ]
    max_members: Annotated[
        UInt32,
        Field(
            alias="maxMembers",
            description="Positive maximum roster size accepted by Orchestration (1..12).",
            gt=0,
            le=MAX_DAG_RUN_MEMBERS,
        ),
    ]
    max_spawn_depth: Annotated[
        DagRunUInt8,
        Field(alias="maxSpawnDepth", description="Maximum nested spawn depth."),
    ]
    max_total_turns: Annotated[
        UInt64,
        Field(alias="maxTotalTurns", description="Positive maximum total DAG-run turns.", gt=0),
    ]
    required_verifier_quorum: Annotated[
        UInt32,
        Field(
            alias="requiredVerifierQuorum",
            description="Positive required independent verifier quorum.",
            gt=0,
        ),
    ]
    scope: Annotated[
        WorkspaceQueryScopeSchema,
        Field(description="Required operator-owned Workspace scope proof."),
    ]
    forge_session_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="forgeSessionId", description="Canonical non-nil Forge session UUID."),
    ]
    baseline_member_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="baselineMemberId", description="Canonical non-nil baseline member UUID."),
    ]
    excluded_models: Annotated[
        list[str] | None,
        Field(
            alias="excludedModels",
            description="Optional model or family identifiers excluded from DAG-run routing.",
        ),
    ]
    staffing_policy: Annotated[
        DagRunStaffingPolicyKind | None,
        Field(
            alias="staffingPolicy",
            description="Optional canonical staffing policy kind (AUTO or MANUAL).",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional excludedModels or staffingPolicy is omitted.

        Args:
            value: Unvalidated request payload.
        Return:
            Normalized request payload.
        """
        result = _normalize_create_optional_fields(value=value, include_scope=False)
        return result

    @field_validator("excluded_models")
    @classmethod
    def validate_nonblank_excluded_models(cls, value: list[str] | None) -> list[str] | None:
        """Reject blank model identifiers in excludedModels.

        Args:
            value: Optional list of excluded model identifiers.
        Return:
            Validated list of excluded model identifiers or None.
        """
        _ = _clean_excluded_models(values=value)
        result = value
        return result

    def to_inner_dto(self) -> ForgeCreateDagRunCommandDto:
        """Convert the validated Forge-backed request into an immutable command.

        Args:
            None.
        Return:
            Complete Forge-backed DAG-run command.
        """
        scope = WorkspaceQueryScopeDto(
            workspace_id=self.scope.workspace_id,
            location_id=self.scope.location_id,
            location_revision=self.scope.location_revision,
            workspace_revision=self.scope.workspace_revision,
            locator=self.scope.locator,
        )
        staffing_policy = (
            StaffingPolicyKindEnum(self.staffing_policy)
            if self.staffing_policy is not None
            else None
        )
        result = ForgeCreateDagRunCommandDto(
            request_id=self.request_id,
            title=self.title,
            max_members=self.max_members,
            max_spawn_depth=self.max_spawn_depth,
            max_total_turns=self.max_total_turns,
            required_verifier_quorum=self.required_verifier_quorum,
            scope=scope,
            forge_session_id=self.forge_session_id,
            baseline_member_id=self.baseline_member_id,
            excluded_models=_clean_excluded_models(values=self.excluded_models),
            staffing_policy=staffing_policy,
        )
        return result


class AddDagRunMemberRequest(StrictSchemaModel):
    """Add one typed execution identity to a DAG-run roster."""

    member_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="memberId", description="Canonical non-nil member UUID."),
    ]
    roster_name: Annotated[
        NonBlankDagRunRosterName,
        Field(alias="rosterName", description="Nonblank stable member roster name.", min_length=1),
    ]
    role_kind: Annotated[
        DagRunRoleKindInput,
        Field(alias="roleKind", description="Source-accepted role kind spelling."),
    ]
    parent_member_id: Annotated[
        NonNilCanonicalDagRunUUID | None,
        Field(
            alias="parentMemberId",
            description="Canonical non-nil parent member UUID, or null for a root member.",
        ),
    ]
    workspace_mode: Annotated[
        DagRunWorkspaceModeInput,
        Field(alias="workspaceMode", description="Source-accepted workspace mode spelling."),
    ]
    worktree_path: Annotated[
        str | None,
        Field(alias="worktreePath", description="Member worktree path, or null when absent."),
    ]
    identity: Annotated[
        DagRunExecutionAuthorRequestSchema,
        Field(description="Profile, Workspace participant, and principal identity."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional parentMemberId or worktreePath is omitted.

        Args:
            value: Unvalidated add-member request payload.
        Return:
            Normalized request payload.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("parentMemberId", None)
        normalized.setdefault("worktreePath", None)
        result: JsonValue = normalized
        return result

    def to_inner_dto(self) -> AddDagRunMemberCommandDto:
        """Convert the validated roster request into an immutable command.

        Args:
            None.
        Return:
            Complete source-shaped member command.
        """
        identity = DagRunMemberIdentityDto(
            profile_id=self.identity.profile_id,
            participant_id=self.identity.participant_id,
            principal=self.identity.principal.to_inner_dto(),
        )
        result = AddDagRunMemberCommandDto(
            member_id=self.member_id,
            roster_name=self.roster_name,
            role_kind=DagRunRoleKindEnum(self.role_kind),
            parent_member_id=self.parent_member_id,
            workspace_mode=DagRunWorkspaceModeEnum(self.workspace_mode),
            worktree_path=self.worktree_path,
            identity=identity,
        )
        return result


class KillDagRunMemberRequest(StrictSchemaModel):
    """Required empty request body for a member kill operation."""

    def to_inner_dto(self) -> KillDagRunMemberCommandDto:
        """Build the immutable empty kill command.

        Args:
            None.
        Return:
            Empty DAG-run member kill command.
        """
        result = KillDagRunMemberCommandDto()
        return result


class CreateDagRunResponse(StrictSchemaModel):
    """Run creation or exact replay result."""

    run: Annotated[DagRunSchema, Field(description="Canonical run readback.")]


class ForgeCreateDagRunResponse(StrictSchemaModel):
    """Forge-backed run result with the authenticated creator identity."""

    run: Annotated[DagRunSchema, Field(description="Canonical run readback.")]
    principal: Annotated[
        PrincipalIdentitySchema,
        Field(description="Authenticated principal that created the DAG run."),
    ]


class DagRunListResponse(StrictSchemaModel):
    """Bounded list of DAG runs in one Workspace."""

    runs: Annotated[list[DagRunSchema], Field(description="Canonical DAG-run records.")]


class DagRunEscalationSchema(StrictSchemaModel):
    """First-class persistent HUMAN_REVIEW escalation record on DAG-run inspection."""

    escalation_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="escalationId", description="Unique canonical escalation UUID."),
    ]
    reason_code: Annotated[
        DagRunEscalationReasonCode,
        Field(alias="reasonCode", description="Machine-readable escalation reason code."),
    ]
    lifecycle_status: Annotated[
        EscalationLifecycleStatus,
        Field(alias="lifecycleStatus", description="Escalation resolution lifecycle state."),
    ]
    summary: Annotated[str, Field(description="Human-readable summary of why escalation opened.")]
    failed_member_ids: Annotated[
        list[NonNilCanonicalDagRunUUID],
        Field(
            alias="failedMemberIds",
            description="Canonical member UUIDs linked to the escalation.",
        ),
    ]
    opened_at_ms: Annotated[
        int,
        Field(alias="openedAtMs", ge=0, description="Epoch milliseconds when escalation opened."),
    ]
    resolved_at_ms: Annotated[
        int | None,
        Field(
            alias="resolvedAtMs",
            description="Epoch milliseconds when resolved, or null when open.",
        ),
    ]
    resolved_by: Annotated[
        str | None,
        Field(alias="resolvedBy", description="Identity or flow that resolved the escalation."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional escalation resolution keys are omitted.

        Args:
            value: Unvalidated escalation payload.
        Return:
            Normalized escalation payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("resolvedAtMs", None)
        normalized.setdefault("resolvedBy", None)
        result: JsonValue = normalized
        return result


class DagRunInspectionResponse(StrictSchemaModel):
    """Canonical DAG-run snapshot, roster members, verification panel, verdicts, and driver state."""

    run: Annotated[DagRunSchema, Field(description="Canonical run readback.")]
    members: Annotated[list[DagRunMemberSchema], Field(description="Current run roster.")]
    verification_panel: Annotated[
        DagRunVerificationPanelSchema | None,
        Field(
            alias="verificationPanel",
            description="Active verification panel, or null when absent.",
        ),
    ]
    verdicts: Annotated[list[DagRunVerdictSchema], Field(description="Recorded verifier verdicts.")]
    driver_status: Annotated[
        DagRunDriverStatus | None,
        Field(
            alias="driverStatus",
            description="Optional autonomous driver lifecycle status, or null when absent.",
        ),
    ]
    terminal_disposition: Annotated[
        DagRunTerminalDisposition | None,
        Field(
            alias="terminalDisposition",
            description="Optional autonomous terminal disposition, or null when absent.",
        ),
    ]
    terminal_summary: Annotated[
        str | None,
        Field(
            alias="terminalSummary",
            max_length=MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS,
            description="Optional coordinator terminal synthesis summary, or null when absent.",
        ),
    ]
    acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionSchema],
        Field(
            alias="acceptanceCriteria",
            description="Declared acceptance criteria with evaluation status; empty when none.",
        ),
    ]
    settlement_mode: Annotated[
        DagSettlementMode | None,
        Field(
            alias="settlementMode",
            description="Configured settlement lane for this DAG run, or null if legacy.",
        ),
    ]
    settlement_quality: Annotated[
        SettlementQuality | None,
        Field(
            alias="settlementQuality",
            description="Observed settlement completeness quality, or null when unsettled.",
        ),
    ]
    active_escalation: Annotated[
        DagRunEscalationSchema | None,
        Field(
            alias="activeEscalation",
            description="Open HUMAN_REVIEW escalation details, or null when none is open.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional panel or driver keys are omitted.

        Args:
            value: Unvalidated inspection payload.
        Return:
            Normalized inspection payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("verificationPanel", None)
        normalized.setdefault("driverStatus", None)
        normalized.setdefault("terminalDisposition", None)
        normalized.setdefault("terminalSummary", None)
        normalized.setdefault("settlementMode", None)
        normalized.setdefault("settlementQuality", None)
        normalized.setdefault("activeEscalation", None)
        result: JsonValue = normalized
        return result


class KillDagRunMemberResponse(StrictSchemaModel):
    """Killed target member and cascade-cancelled descendant helpers."""

    killed_members: Annotated[
        list[DagRunMemberSchema],
        Field(alias="killedMembers", description="Members killed by this request."),
    ]


class DeleteDagRunResponse(StrictSchemaModel):
    """Authoritative hard-delete receipt from DELETE /v1/workspaces/{id}/dag-runs/{id}."""

    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="workspaceId", description="Workspace UUID owning the DAG run."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="dagRunId", description="Target DAG-run UUID."),
    ]
    deleted: Annotated[
        bool,
        Field(description="True when the DAG run existed and was hard-deleted."),
    ]


class DagRunScopeIdentity(StrictSchemaModel):
    """Comparable run identity used to check source path echoes."""

    workspace_id: Annotated[DagRunUUID, Field(description="Workspace UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(description="DAG-run UUID.")]


class DagRunMemberScopeIdentity(StrictSchemaModel):
    """Comparable member identity used to check source path echoes."""

    workspace_id: Annotated[DagRunUUID, Field(description="Workspace UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(description="DAG-run UUID.")]
    member_id: Annotated[DagRunUUID, Field(description="Member UUID.")]
