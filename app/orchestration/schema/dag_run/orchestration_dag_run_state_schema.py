"""Strict schemas for reusable source-shaped Orchestration DAG-run records."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPreferenceSchema,
    PrincipalIdentitySchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunAcceptanceCriterionStatus,
    DagRunEventAuthorKind,
    DagRunExecutionPlanKind,
    DagRunMemberState,
    DagRunPanelSeatKind,
    DagRunRevision,
    DagRunRoleKind,
    DagRunSnapshotAttempt,
    DagRunStaffingPolicyKind,
    DagRunState,
    DagRunUInt8,
    DagRunUUID,
    DagRunVerdictOutcome,
    DagRunWorkspaceMode,
)
from app.orchestration.schema.types.orchestration_types import Int64, UInt32, UInt64
from app.shared.base_schema import StrictSchemaModel

_RUN_OPTIONAL_NULLABLE_KEYS: tuple[str, ...] = (
    "convergedCommitOid",
    "convergedTreeBlake3Hex",
    "convergedDiffDigestHex",
    "settlementRequestId",
    "teamId",
    "organizationId",
)
_MEMBER_OPTIONAL_NULLABLE_KEYS: tuple[str, ...] = (
    "parentMemberId",
    "worktreePath",
    "executionPreference",
    "activeSnapshotId",
    "latestSnapshotId",
    "latestSnapshotAttempt",
    "lastOutputCommitOid",
    "lastOutputTreeBlake3Hex",
)
_EVENT_OPTIONAL_NULLABLE_KEYS: tuple[str, ...] = (
    "authorMemberId",
    "authorEpoch",
)


class DagRunSchema(StrictSchemaModel):
    """Canonical durable DAG-run projection."""

    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    workspace_id: Annotated[DagRunUUID, Field(alias="workspaceId", description="Workspace UUID.")]
    title: Annotated[str, Field(description="DAG-run title.")]
    state: Annotated[DagRunState, Field(description="Canonical durable run state.")]
    execution_plan: Annotated[
        DagRunExecutionPlanKind,
        Field(alias="executionPlan", description="Persisted execution plan kind (GRAPH)."),
    ]
    staffing_policy: Annotated[
        DagRunStaffingPolicyKind,
        Field(
            alias="staffingPolicy", description="Persisted staffing policy kind (AUTO or MANUAL)."
        ),
    ]
    max_members: Annotated[UInt32, Field(alias="maxMembers", description="Member capacity.")]
    max_spawn_depth: Annotated[
        DagRunUInt8,
        Field(alias="maxSpawnDepth", description="Maximum spawn depth."),
    ]
    max_total_turns: Annotated[
        UInt64,
        Field(alias="maxTotalTurns", description="Total turn budget."),
    ]
    total_turns_used: Annotated[
        UInt64,
        Field(alias="totalTurnsUsed", description="Turns consumed so far."),
    ]
    required_verifier_quorum: Annotated[
        UInt32,
        Field(alias="requiredVerifierQuorum", description="Required verifier quorum."),
    ]
    baseline_commit_oid: Annotated[
        str,
        Field(alias="baselineCommitOid", description="Baseline Git commit OID."),
    ]
    baseline_tree_blake3_hex: Annotated[
        str,
        Field(alias="baselineTreeBlake3Hex", description="Baseline tree BLAKE3 digest."),
    ]
    converged_commit_oid: Annotated[
        str | None,
        Field(alias="convergedCommitOid", description="Converged commit OID or null."),
    ]
    converged_tree_blake3_hex: Annotated[
        str | None,
        Field(alias="convergedTreeBlake3Hex", description="Converged tree digest or null."),
    ]
    converged_diff_digest_hex: Annotated[
        str | None,
        Field(alias="convergedDiffDigestHex", description="Converged diff digest or null."),
    ]
    settlement_request_id: Annotated[
        DagRunUUID | None,
        Field(alias="settlementRequestId", description="Settlement request UUID or null."),
    ]
    revision: Annotated[DagRunRevision, Field(description="Positive DAG-run revision.")]
    created_at_ms: Annotated[
        Int64,
        Field(alias="createdAtMs", description="Creation time in milliseconds."),
    ]
    updated_at_ms: Annotated[
        Int64,
        Field(alias="updatedAtMs", description="Update time in milliseconds."),
    ]
    replayed: Annotated[bool, Field(description="Whether the source replayed the request.")]
    excluded_models: Annotated[
        list[str],
        Field(
            alias="excludedModels",
            description="Excluded model or family identifiers persisted on the run.",
        ),
    ]
    team_id: Annotated[
        DagRunUUID | None,
        Field(
            alias="teamId",
            description="Bound Organization Team UUID, when staffed by a Team.",
        ),
    ]
    organization_id: Annotated[
        DagRunUUID | None,
        Field(
            alias="organizationId",
            description="Bound native Organization UUID, when staffed by its Team.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted nullable or empty-list source fields.

        Args:
            value: Unvalidated DAG-run JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            result: JsonValue = value
            return result
        normalized = dict(value)
        for key in _RUN_OPTIONAL_NULLABLE_KEYS:
            normalized.setdefault(key, None)
        normalized.setdefault("excludedModels", [])
        result = normalized
        return result


class DagRunMemberIdentitySchema(StrictSchemaModel):
    """Three-axis profile, participant and principal identity for a member."""

    profile_id: Annotated[DagRunUUID, Field(alias="profileId", description="Profile UUID.")]
    participant_id: Annotated[
        DagRunUUID,
        Field(alias="participantId", description="Participant UUID."),
    ]
    principal: Annotated[PrincipalIdentitySchema, Field(description="Authenticated principal.")]


class DagRunMemberSchema(StrictSchemaModel):
    """Canonical durable DAG-run member projection."""

    member_id: Annotated[DagRunUUID, Field(alias="memberId", description="Member UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    workspace_id: Annotated[DagRunUUID, Field(alias="workspaceId", description="Workspace UUID.")]
    roster_name: Annotated[str, Field(alias="rosterName", description="Roster display name.")]
    role_kind: Annotated[
        DagRunRoleKind, Field(alias="roleKind", description="Canonical member role.")
    ]
    parent_member_id: Annotated[
        DagRunUUID | None,
        Field(alias="parentMemberId", description="Parent member UUID or null."),
    ]
    spawn_depth: Annotated[DagRunUInt8, Field(alias="spawnDepth", description="Spawn depth.")]
    workspace_mode: Annotated[
        DagRunWorkspaceMode,
        Field(alias="workspaceMode", description="Canonical workspace mode."),
    ]
    worktree_path: Annotated[
        str | None,
        Field(alias="worktreePath", description="Worktree path or null."),
    ]
    member_state: Annotated[
        DagRunMemberState,
        Field(alias="memberState", description="Canonical member state."),
    ]
    identity: Annotated[
        DagRunMemberIdentitySchema, Field(description="Three-axis member identity.")
    ]
    execution_preference: Annotated[
        ExecutionPreferenceSchema | None,
        Field(
            alias="executionPreference",
            description="Authoritative CLI execution preference or null.",
        ),
    ]
    committed_seen_seq: Annotated[
        UInt64,
        Field(alias="committedSeenSeq", description="Highest committed event sequence seen."),
    ]
    inflight_target_seq: Annotated[
        UInt64,
        Field(alias="inflightTargetSeq", description="In-flight event target sequence."),
    ]
    queued_wake_seq: Annotated[
        UInt64,
        Field(alias="queuedWakeSeq", description="Highest queued wakeup event sequence."),
    ]
    active_snapshot_id: Annotated[
        DagRunUUID | None,
        Field(alias="activeSnapshotId", description="Active execution snapshot UUID or null."),
    ]
    latest_snapshot_id: Annotated[
        DagRunUUID | None,
        Field(
            alias="latestSnapshotId",
            description="Latest execution snapshot UUID preserved after turn completion or null.",
        ),
    ]
    latest_snapshot_attempt: Annotated[
        DagRunSnapshotAttempt | None,
        Field(
            alias="latestSnapshotAttempt",
            description="Positive execution snapshot attempt for latestSnapshotId or null.",
        ),
    ]
    attempt_epoch: Annotated[
        UInt64, Field(alias="attemptEpoch", description="Member attempt epoch.")
    ]
    turns_used: Annotated[UInt64, Field(alias="turnsUsed", description="Turns consumed by member.")]
    last_output_commit_oid: Annotated[
        str | None,
        Field(alias="lastOutputCommitOid", description="Last output commit OID or null."),
    ]
    last_output_tree_blake3_hex: Annotated[
        str | None,
        Field(alias="lastOutputTreeBlake3Hex", description="Last output tree digest or null."),
    ]
    created_at_ms: Annotated[
        Int64,
        Field(alias="createdAtMs", description="Creation time in milliseconds."),
    ]
    updated_at_ms: Annotated[
        Int64,
        Field(alias="updatedAtMs", description="Update time in milliseconds."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted nullable member fields.

        Args:
            value: Unvalidated DAG-run member JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            result: JsonValue = value
            return result
        normalized = dict(value)
        for key in _MEMBER_OPTIONAL_NULLABLE_KEYS:
            normalized.setdefault(key, None)
        result = normalized
        return result


class DagRunEventSchema(StrictSchemaModel):
    """Canonical structured DAG-run event projection."""

    event_id: Annotated[DagRunUUID, Field(alias="eventId", description="Event UUID.")]
    workspace_id: Annotated[DagRunUUID, Field(alias="workspaceId", description="Workspace UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    seq: Annotated[UInt64, Field(description="Monotonic DAG-run event sequence.")]
    author_kind: Annotated[
        DagRunEventAuthorKind,
        Field(alias="authorKind", description="Canonical event author kind (MEMBER or SYSTEM)."),
    ]
    author_member_id: Annotated[
        DagRunUUID | None,
        Field(alias="authorMemberId", description="Author member UUID or null for SYSTEM."),
    ]
    author_name: Annotated[
        str,
        Field(alias="authorName", description="Author roster name or SYSTEM."),
    ]
    author_epoch: Annotated[
        UInt64 | None,
        Field(alias="authorEpoch", description="Author attempt epoch or null."),
    ]
    body: Annotated[str, Field(description="Structured event body.")]
    created_at_ms: Annotated[
        Int64,
        Field(alias="createdAtMs", description="Creation time in milliseconds."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted nullable event fields.

        Args:
            value: Unvalidated DAG-run event JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            result: JsonValue = value
            return result
        normalized = dict(value)
        for key in _EVENT_OPTIONAL_NULLABLE_KEYS:
            normalized.setdefault(key, None)
        result = normalized
        return result


class DagRunPanelSeatSchema(StrictSchemaModel):
    """Seat projection in a DAG-run verification panel."""

    member_id: Annotated[DagRunUUID, Field(alias="memberId", description="Member UUID.")]
    seat_kind: Annotated[
        DagRunPanelSeatKind, Field(alias="seatKind", description="Canonical seat kind.")
    ]
    assigned_at_ms: Annotated[
        Int64,
        Field(alias="assignedAtMs", description="Assignment time in milliseconds."),
    ]


class DagRunVerificationPanelSchema(StrictSchemaModel):
    """Canonical adversarial verifier panel projection."""

    panel_id: Annotated[DagRunUUID, Field(alias="panelId", description="Panel UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    workspace_id: Annotated[DagRunUUID, Field(alias="workspaceId", description="Workspace UUID.")]
    required_quorum: Annotated[
        UInt32,
        Field(alias="requiredQuorum", description="Required accepted verdict count."),
    ]
    auto_created: Annotated[
        bool, Field(alias="autoCreated", description="Whether source auto-created panel.")
    ]
    seats: Annotated[list[DagRunPanelSeatSchema], Field(description="Author and verifier seats.")]
    created_at_ms: Annotated[
        Int64,
        Field(alias="createdAtMs", description="Creation time in milliseconds."),
    ]
    replayed: Annotated[bool, Field(description="Whether source replayed panel creation.")]


class DagRunVerdictSchema(StrictSchemaModel):
    """Canonical recorded DAG-run verifier verdict."""

    verdict_id: Annotated[DagRunUUID, Field(alias="verdictId", description="Verdict UUID.")]
    request_id: Annotated[DagRunUUID, Field(alias="requestId", description="Request UUID.")]
    panel_id: Annotated[DagRunUUID, Field(alias="panelId", description="Panel UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    verifier_member_id: Annotated[
        DagRunUUID,
        Field(alias="verifierMemberId", description="Verifier member UUID."),
    ]
    outcome: Annotated[DagRunVerdictOutcome, Field(description="Canonical verdict outcome.")]
    reviewed_diff_digest_hex: Annotated[
        str,
        Field(alias="reviewedDiffDigestHex", description="Reviewed diff digest."),
    ]
    rationale: Annotated[str, Field(description="Verifier rationale.")]
    recorded_at_ms: Annotated[
        Int64,
        Field(alias="recordedAtMs", description="Recording time in milliseconds."),
    ]
    replayed: Annotated[bool, Field(description="Whether source replayed verdict creation.")]


class DagRunAcceptanceCriterionSchema(StrictSchemaModel):
    """Declared DAG-run acceptance criterion with its current Orchestration evaluation."""

    id: Annotated[str, Field(description="Criterion id declared at launch.")]
    text: Annotated[str, Field(description="Criterion text declared at launch.")]
    status: Annotated[
        DagRunAcceptanceCriterionStatus,
        Field(description="Closed evaluation status (PENDING, MET, UNMET, or UNOBSERVED)."),
    ]
    evidence: Annotated[
        str | None,
        Field(description="Evaluation evidence recorded by Orchestration, or null when absent."),
    ]


class DagRunConvergenceGateSchema(StrictSchemaModel):
    """Verified quorum proof attached to a converged DAG run."""

    panel_id: Annotated[DagRunUUID, Field(alias="panelId", description="Panel UUID.")]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="DAG-run UUID.")]
    converged_diff_digest_hex: Annotated[
        str,
        Field(alias="convergedDiffDigestHex", description="Converged diff digest."),
    ]
    required_quorum: Annotated[
        UInt32,
        Field(alias="requiredQuorum", description="Required accepted verdict count."),
    ]
    accepted_verdicts: Annotated[
        list[DagRunVerdictSchema],
        Field(alias="acceptedVerdicts", description="Accepted verifier verdicts."),
    ]
