"""Strict request and response contracts for Orchestration DAG-run member turns."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_schema import (
    LaunchLedgerRecordSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunEventSchema,
    DagRunMemberSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
    ExecutionPreferenceSchema,
    ExecutionTimeoutsSchema,
    McpGrantSchema,
)
from app.orchestration.schema.types.autonomy_types import (
    DagRevision,
    PositiveInt64,
    SignedInt32,
    UnixTimestampMs,
    WorkAttempt,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunCommitOid,
    NonNilDagRunUUID,
    NonZeroDigestHex,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID, fill_optional_wire_keys
from app.shared.utils.model_policy import require_active_model

_SWITCH_OPTIONAL_KEYS: tuple[str, ...] = (
    "newProfileId",
    "requestId",
    "profileId",
    "expectedProfileRevision",
    "newPreference",
)


class DagRunMcpGrantRequestSchema(McpGrantSchema):
    """Validate the exact non-nil MCP grant window accepted by DAG-run dispatch."""

    token_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="tokenId", description="Canonical non-nil MCP token UUID."),
    ]
    issued_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="issuedAtMs", description="Grant issue time in milliseconds."),
    ]
    expires_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="expiresAtMs", description="Grant expiration time in milliseconds."),
    ]

    @model_validator(mode="after")
    def validate_grant_window(self) -> Self:
        """Require a grant that expires after it was issued.

        Args:
            None.
        Return:
            Validated immutable MCP grant request.
        """
        if self.expires_at_ms <= self.issued_at_ms:
            raise ValueError("MCP grant expiration must follow issue time")
        result = self
        return result


class _DispatchDagRunTurnBase(StrictSchemaModel):
    """Required execution controls shared by all DAG-run turn dispatch payloads."""

    snapshot_request_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="snapshotRequestId", description="Canonical snapshot request UUID."),
    ]
    snapshot_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="snapshotId", description="Canonical execution snapshot UUID."),
    ]
    activity_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="activityId", description="Canonical activity UUID."),
    ]
    default_worktree_path: Annotated[
        str,
        Field(alias="defaultWorktreePath", description="Requested default worktree path."),
    ]
    lease_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="leaseId", description="Canonical lease UUID."),
    ]
    lease_revision: Annotated[
        PositiveInt64,
        Field(alias="leaseRevision", description="Positive signed-64-bit lease revision."),
    ]
    lease_expires_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="leaseExpiresAtMs", description="Lease expiration time in milliseconds."),
    ]
    mcp_grant: Annotated[
        DagRunMcpGrantRequestSchema | None,
        Field(alias="mcpGrant", description="Optional bounded MCP grant metadata."),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema,
        Field(description="Explicit execution permission flags."),
    ]
    timeouts: Annotated[
        ExecutionTimeoutsSchema,
        Field(description="Positive bounded process supervision timeouts."),
    ]
    dispatched_at_ms: Annotated[
        UnixTimestampMs | None,
        Field(alias="dispatchedAtMs", description="Dispatch timestamp override, or null."),
    ]
    clean_exit_output_commit_oid: Annotated[
        DagRunCommitOid | None,
        Field(
            alias="cleanExitOutputCommitOid", description="Clean-exit output commit OID, or null."
        ),
    ]
    clean_exit_output_tree_blake3_hex: Annotated[
        NonZeroDigestHex | None,
        Field(
            alias="cleanExitOutputTreeBlake3Hex",
            description="Clean-exit nonzero output tree digest, or null.",
        ),
    ]

    @model_validator(mode="after")
    def validate_dispatch_controls(self) -> Self:
        """Require the source client's worktree and optional-output controls.

        Args:
            None.
        Return:
            Validated immutable dispatch request.
        """
        if not self.default_worktree_path.strip():
            raise ValueError("defaultWorktreePath must not be blank")
        if (self.clean_exit_output_commit_oid is None) != (
            self.clean_exit_output_tree_blake3_hex is None
        ):
            raise ValueError("Clean-exit commit and tree digest must be provided together")
        result = self
        return result


class DispatchDagRunTurnStandardRequest(_DispatchDagRunTurnBase):
    """Dispatch one queued member turn with subagents omitted (normalized to disabled)."""


class DispatchDagRunTurnWithSubagentsRequest(_DispatchDagRunTurnBase):
    """Dispatch one queued member turn with explicit subagent policy control."""

    allow_subagents: Annotated[
        bool,
        Field(
            alias="allowSubagents",
            description="Whether this node may invoke role-bounded subagents.",
        ),
    ]


type DispatchDagRunTurnRequest = (
    DispatchDagRunTurnWithSubagentsRequest | DispatchDagRunTurnStandardRequest
)


class SwitchDagRunMemberModelRequest(StrictSchemaModel):
    """Rebind a quota-suspended member or update its profile preference."""

    new_profile_id: Annotated[
        NonNilDagRunUUID | None,
        Field(alias="newProfileId", description="Existing active profile UUID, or null."),
    ]
    request_id: Annotated[
        NonNilDagRunUUID | None,
        Field(alias="requestId", description="Profile preference mutation request UUID, or null."),
    ]
    profile_id: Annotated[
        NonNilDagRunUUID | None,
        Field(alias="profileId", description="Target profile UUID, or null."),
    ]
    expected_profile_revision: Annotated[
        PositiveInt64 | None,
        Field(
            alias="expectedProfileRevision",
            description="Expected positive profile revision, or null.",
        ),
    ]
    new_preference: Annotated[
        ExecutionPreferenceSchema | None,
        Field(alias="newPreference", description="New execution preference, or null."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted target fields before shape validation.

        Args:
            value: Unvalidated model-switch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=(*((key, None) for key in _SWITCH_OPTIONAL_KEYS),),
        )
        return result

    @model_validator(mode="after")
    def validate_switch_target(self) -> Self:
        """Require exactly one source-supported switch target shape.

        Args:
            None.
        Return:
            Validated immutable model-switch request.
        """
        rebind_shape = self.new_profile_id is not None and all(
            value is None
            for value in (
                self.request_id,
                self.profile_id,
                self.expected_profile_revision,
                self.new_preference,
            )
        )
        update_shape = self.new_profile_id is None and all(
            value is not None
            for value in (
                self.request_id,
                self.profile_id,
                self.expected_profile_revision,
                self.new_preference,
            )
        )
        if not (rebind_shape or update_shape):
            raise ValueError("Model switch must match one source-supported target shape")
        if self.new_preference is not None:
            require_active_model(
                model=self.new_preference.preferred_model,
                label="newPreference.preferredModel",
            )
        result = self
        return result


class DagRunClaimedTurnBatchSchema(StrictSchemaModel):
    """Coalesced event batch claimed for one supervised DAG-run member turn."""

    dag_run_id: Annotated[
        WireUUID,
        Field(alias="dagRunId", description="DAG-run UUID bound to this turn."),
    ]
    member: Annotated[DagRunMemberSchema, Field(description="Member after claiming the turn.")]
    snapshot_id: Annotated[
        WireUUID,
        Field(alias="snapshotId", description="Fenced execution snapshot UUID."),
    ]
    committed_seen_seq: Annotated[
        UInt64,
        Field(alias="committedSeenSeq", description="Committed event sequence watermark."),
    ]
    inflight_target_seq: Annotated[
        UInt64,
        Field(alias="inflightTargetSeq", description="In-flight event sequence watermark."),
    ]
    events: Annotated[
        list[DagRunEventSchema],
        Field(description="Ordered unread events coalesced into this turn."),
    ]
    total_body_bytes: Annotated[
        UInt64,
        Field(alias="totalBodyBytes", description="UTF-8 body bytes included in the batch."),
    ]


class CommittedExecutionSnapshotSchema(StrictSchemaModel):
    """Immutable execution snapshot sealed for this dispatch."""

    snapshot_id: Annotated[WireUUID, Field(alias="snapshotId", description="Snapshot UUID.")]
    workspace_id: Annotated[WireUUID, Field(alias="workspaceId", description="Workspace UUID.")]
    goal_id: Annotated[WireUUID, Field(alias="goalId", description="Goal UUID.")]
    dag_revision: Annotated[DagRevision, Field(alias="dagRevision", description="DAG revision.")]
    node_id: Annotated[WireUUID, Field(alias="nodeId", description="DAG node UUID.")]
    assignment_id: Annotated[
        WireUUID,
        Field(alias="assignmentId", description="Agent assignment UUID."),
    ]
    attempt: Annotated[WorkAttempt, Field(description="Zero-based execution attempt.")]
    activity_id: Annotated[WireUUID, Field(alias="activityId", description="Activity UUID.")]
    profile_id: Annotated[WireUUID, Field(alias="profileId", description="Agent Profile UUID.")]
    profile_revision: Annotated[
        PositiveInt64,
        Field(alias="profileRevision", description="Committed Profile revision."),
    ]
    resolved_engine: Annotated[
        str,
        Field(alias="resolvedEngine", description="Resolved execution engine name."),
    ]
    resolved_model: Annotated[
        str,
        Field(alias="resolvedModel", description="Resolved execution model."),
    ]
    resolved_reasoning: Annotated[
        str | None,
        Field(alias="resolvedReasoning", description="Resolved reasoning mode, or null."),
    ]
    role_prompt_digest_hex: Annotated[
        str | None,
        Field(alias="rolePromptDigestHex", description="Role-prompt digest, or null."),
    ]
    worktree_path: Annotated[
        str,
        Field(alias="worktreePath", description="Committed worktree path."),
    ]
    lease_id: Annotated[WireUUID, Field(alias="leaseId", description="Lease UUID.")]
    lease_revision: Annotated[
        UInt64,
        Field(alias="leaseRevision", description="Committed lease revision."),
    ]
    lease_expires_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="leaseExpiresAtMs", description="Lease expiration timestamp."),
    ]
    mcp_grant: Annotated[
        McpGrantSchema | None,
        Field(alias="mcpGrant", description="Committed MCP grant, or null."),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema,
        Field(description="Committed execution permissions."),
    ]
    timeouts: Annotated[
        ExecutionTimeoutsSchema,
        Field(description="Committed supervision timeouts."),
    ]
    committed_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="committedAtMs", description="Snapshot commit timestamp."),
    ]


class DispatchedTurnSupervisionSchema(StrictSchemaModel):
    """Process supervision observation and durable launch-ledger record."""

    status: Annotated[str, Field(min_length=1, description="Non-empty supervision result.")]
    ledger: Annotated[
        LaunchLedgerRecordSchema,
        Field(description="Durable launch-ledger record for this dispatch."),
    ]
    exit_code: Annotated[
        SignedInt32 | None,
        Field(alias="exitCode", description="Process exit code, or null."),
    ]
    termination: Annotated[
        str | None,
        Field(description="Termination disposition, or null."),
    ]
    unknown_reason: Annotated[
        str | None,
        Field(alias="unknownReason", description="Unknown supervision reason, or null."),
    ]


class ModelAutoFailoverReceiptSchema(StrictSchemaModel):
    """Automatic model switch applied after a failed turn."""

    workspace_id: Annotated[
        WireUUID,
        Field(alias="workspaceId", description="Workspace UUID of the switched member."),
    ]
    dag_run_id: Annotated[
        WireUUID,
        Field(alias="dagRunId", description="DAG-run UUID of the switched member."),
    ]
    member_id: Annotated[
        WireUUID,
        Field(alias="memberId", description="Switched member UUID."),
    ]
    roster_name: Annotated[
        str,
        Field(alias="rosterName", description="Member roster name."),
    ]
    from_provider: Annotated[
        str,
        Field(alias="fromProvider", description="Provider that failed."),
    ]
    from_model_id: Annotated[
        str,
        Field(alias="fromModelId", description="Model that failed."),
    ]
    to_provider: Annotated[
        str,
        Field(alias="toProvider", description="Provider switched to."),
    ]
    to_model_id: Annotated[
        str,
        Field(alias="toModelId", description="Model switched to."),
    ]
    to_effect: Annotated[
        str,
        Field(alias="toEffect", description="Reasoning effort switched to."),
    ]
    failure_kind: Annotated[
        str,
        Field(alias="failureKind", description="Source failure kind that caused the switch."),
    ]
    cooldown_until_ms: Annotated[
        UnixTimestampMs,
        Field(alias="cooldownUntilMs", description="Failed model cooldown end in milliseconds."),
    ]
    switch_ordinal_for_turn: Annotated[
        UInt32,
        Field(alias="switchOrdinalForTurn", description="Switch ordinal within the turn."),
    ]
    preserved_committed_seen_seq: Annotated[
        UInt64,
        Field(
            alias="preservedCommittedSeenSeq",
            description="Committed event watermark kept across the switch.",
        ),
    ]
    switched_at_ms: Annotated[
        UnixTimestampMs,
        Field(alias="switchedAtMs", description="Switch time in milliseconds."),
    ]


class DispatchedTurnDispositionSchema(StrictSchemaModel):
    """Source member disposition applied after turn supervision."""

    kind: Annotated[str, Field(min_length=1, description="Non-empty source disposition kind.")]
    member: Annotated[DagRunMemberSchema, Field(description="Member after disposition.")]
    exit_code: Annotated[
        SignedInt32 | None,
        Field(alias="exitCode", description="Process exit code, or null."),
    ]
    timed_out: Annotated[
        bool,
        Field(alias="timedOut", description="Whether the turn reached its timeout."),
    ]
    auto_failover_receipt: Annotated[
        ModelAutoFailoverReceiptSchema | None,
        Field(alias="autoFailoverReceipt", description="Automatic model switch, or null."),
    ]


class DispatchDagRunTurnResponse(StrictSchemaModel):
    """Full receipt for one supervised DAG-run member turn."""

    claimed_batch: Annotated[
        DagRunClaimedTurnBatchSchema,
        Field(alias="claimedBatch", description="Claimed input events and member state."),
    ]
    committed_snapshot: Annotated[
        CommittedExecutionSnapshotSchema,
        Field(alias="committedSnapshot", description="Frozen execution input snapshot."),
    ]
    supervision: Annotated[
        DispatchedTurnSupervisionSchema,
        Field(description="Process supervision and launch ledger."),
    ]
    disposition: Annotated[
        DispatchedTurnDispositionSchema,
        Field(description="Source-owned member turn disposition."),
    ]
    used_parent_spawner_slot: Annotated[
        bool,
        Field(
            alias="usedParentSpawnerSlot",
            description="Whether parent-spawner capacity was used.",
        ),
    ]


class DagRunModelSwitchResponse(StrictSchemaModel):
    """Receipt after a quota-suspended member is switched and requeued."""

    member: Annotated[DagRunMemberSchema, Field(description="Member after profile switch.")]
    profile_id: Annotated[WireUUID, Field(alias="profileId", description="Resolved Profile UUID.")]
    profile_revision: Annotated[
        PositiveInt64,
        Field(alias="profileRevision", description="Resolved positive Profile revision."),
    ]
    resolved_preference: Annotated[
        ExecutionPreferenceSchema,
        Field(alias="resolvedPreference", description="Resolved execution preference."),
    ]
