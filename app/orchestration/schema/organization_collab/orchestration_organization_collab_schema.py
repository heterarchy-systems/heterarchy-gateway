"""Strict response contracts for 2-tier Organization Collaboration routes."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_collab_types import (
    NonNegativeCollabCount,
    OrganizationCollabDelegationTrigger,
    OrganizationCollabPacketKind,
    OrganizationCollabSelectionMode,
    OrganizationCollabState,
    OrganizationCollabTeamRunState,
    OrganizationCollabUnitKind,
    PositiveCollabCount,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel


class OrganizationCollabSessionSchema(StrictSchemaModel):
    """Durable 2-tier Organization collaboration session projection."""

    collab_session_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="collabSessionId", description="Collaboration session UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Owning native Organization UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Linked Workspace UUID."),
    ]
    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    title: Annotated[str, Field(description="Collaboration session display title.")]
    prompt: Annotated[str, Field(description="Goal prompt driving the collaboration session.")]
    state: Annotated[
        OrganizationCollabState,
        Field(description="Current lifecycle state of the collaboration session."),
    ]
    selection_mode: Annotated[
        OrganizationCollabSelectionMode,
        Field(alias="selectionMode", description="CEO_AUTONOMOUS or EXPLICIT_TEAMS."),
    ]
    selected_team_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="selectedTeamIds", description="Ordered participating Team UUIDs."),
    ]
    ceo_full_delegation: Annotated[
        bool,
        Field(
            alias="ceoFullDelegation",
            description="Whether explicit UI CEO full-delegation mode is enabled.",
        ),
    ]
    max_peer_rejection_rounds: Annotated[
        NonNegativeCollabCount,
        Field(
            alias="maxPeerRejectionRounds",
            description="Configured peer rejection round cap.",
        ),
    ]
    peer_rejection_count: Annotated[
        NonNegativeCollabCount,
        Field(
            alias="peerRejectionCount",
            description="Number of peer rejection rounds consumed so far.",
        ),
    ]
    human_review_reason: Annotated[
        str | None,
        Field(
            alias="humanReviewReason",
            description="Reason awaiting human owner review, or null.",
        ),
    ]
    owner_inbox_item_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="ownerInboxItemId",
            description="Linked Owner Decision Inbox item UUID, or null.",
        ),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation timestamp in Unix milliseconds."),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Last update timestamp in Unix milliseconds."),
    ]

    @model_validator(mode="after")
    def validate_session_timestamps(self) -> Self:
        """Require updatedAtMs to be at least createdAtMs.

        Args:
            None.
        Return:
            Validated OrganizationCollabSessionSchema instance.
        """
        if self.updated_at_ms < self.created_at_ms:
            raise ValueError("Collaboration session updatedAtMs must be >= createdAtMs")
        result = self
        return result


class OrganizationCollabTeamRunSchema(StrictSchemaModel):
    """Child Organization Team DAG-run execution record within a collaboration session."""

    team_run_ordinal: Annotated[
        PositiveCollabCount,
        Field(alias="teamRunOrdinal", description="1-based execution ordinal in the session."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Participating Organization Team UUID."),
    ]
    team_name: Annotated[
        str,
        Field(alias="teamName", description="Display name of the participating Team."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="dagRunId", description="Bound Organization-staffed DAG-run UUID."),
    ]
    attempt_round: Annotated[
        NonNegativeCollabCount,
        Field(alias="attemptRound", description="Attempt round index for this Team run."),
    ]
    run_state: Annotated[
        OrganizationCollabTeamRunState,
        Field(alias="runState", description="Current or terminal state of the child Team run."),
    ]
    worktree_ref: Annotated[
        str | None,
        Field(alias="worktreeRef", description="Isolated Team worktree ref or path, or null."),
    ]
    promoted_commit_oid: Annotated[
        str | None,
        Field(
            alias="promotedCommitOid",
            description="Promoted Git commit OID after convergence, or null.",
        ),
    ]
    started_at_ms: Annotated[
        TimestampMs,
        Field(alias="startedAtMs", description="Start timestamp in Unix milliseconds."),
    ]
    settled_at_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="settledAtMs", description="Settlement timestamp in Unix milliseconds, or null."
        ),
    ]


class OrganizationCollabPacketSchema(StrictSchemaModel):
    """Official external audience-separated packet recorded in a collaboration session."""

    packet_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="packetId", description="Packet UUID."),
    ]
    collab_session_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="collabSessionId", description="Owning collaboration session UUID."),
    ]
    seq: Annotated[
        NonNegativeCollabCount,
        Field(description="Monotonic packet sequence number within the session."),
    ]
    packet_kind: Annotated[
        OrganizationCollabPacketKind,
        Field(alias="packetKind", description="Closed external packet classification."),
    ]
    source_dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="sourceDagRunId",
            description="Emitting child Team DAG-run UUID, or null when emitted by Orchestrator.",
        ),
    ]
    from_unit_kind: Annotated[
        OrganizationCollabUnitKind,
        Field(alias="fromUnitKind", description="Sender unit kind (ORCHESTRATOR or TEAM)."),
    ]
    from_team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="fromTeamId", description="Sender Team UUID, or null for ORCHESTRATOR."),
    ]
    from_display_name: Annotated[
        str,
        Field(alias="fromDisplayName", description="Human-readable sender label."),
    ]
    to_unit_kind: Annotated[
        OrganizationCollabUnitKind,
        Field(alias="toUnitKind", description="Recipient unit kind (ORCHESTRATOR or TEAM)."),
    ]
    to_team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="toTeamId", description="Recipient Team UUID, or null for ORCHESTRATOR."),
    ]
    to_display_name: Annotated[
        str,
        Field(alias="toDisplayName", description="Human-readable recipient label."),
    ]
    summary: Annotated[str, Field(description="Concise official packet summary.")]
    body_markdown: Annotated[
        str,
        Field(alias="bodyMarkdown", description="Full audience-specific markdown packet body."),
    ]
    decision_request: Annotated[
        str | None,
        Field(alias="decisionRequest", description="Explicit decision request for CEO, or null."),
    ]
    risk_and_status: Annotated[
        str | None,
        Field(alias="riskAndStatus", description="Risk and status summary, or null."),
    ]
    acceptance_criteria: Annotated[
        list[str],
        Field(
            alias="acceptanceCriteria",
            description="Peer handoff or rejection acceptance criteria list.",
        ),
    ]
    worktree_snapshot_oid: Annotated[
        str | None,
        Field(
            alias="worktreeSnapshotOid",
            description="Verified Git snapshot OID attached to handoff, or null.",
        ),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation timestamp in Unix milliseconds."),
    ]


class OrganizationCollabDelegatedReceiptSchema(StrictSchemaModel):
    """Durable audit receipt recorded when CEO full-delegation arbitrates or signs off."""

    receipt_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="receiptId", description="Delegation receipt UUID."),
    ]
    collab_session_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="collabSessionId", description="Owning collaboration session UUID."),
    ]
    seq: Annotated[
        NonNegativeCollabCount,
        Field(description="Monotonic receipt sequence number within the session."),
    ]
    trigger_reason: Annotated[
        OrganizationCollabDelegationTrigger,
        Field(
            alias="triggerReason", description="Closed trigger classification for CEO arbitration."
        ),
    ]
    decision_summary: Annotated[
        str,
        Field(alias="decisionSummary", description="Concise CEO arbitration or sign-off summary."),
    ]
    rationale_markdown: Annotated[
        str,
        Field(alias="rationaleMarkdown", description="Full markdown rationale for the decision."),
    ]
    within_workspace_sandbox: Annotated[
        bool,
        Field(
            alias="withinWorkspaceSandbox",
            description="Whether the delegated decision stayed within workspace sandbox permissions.",
        ),
    ]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Record timestamp in Unix milliseconds."),
    ]


class OrganizationCollabListResponse(StrictSchemaModel):
    """Bounded list of 2-tier Organization collaboration sessions."""

    sessions: Annotated[
        list[OrganizationCollabSessionSchema],
        Field(description="Ordered collaboration session summaries."),
    ]


class OrganizationCollabInspectionResponse(StrictSchemaModel):
    """Full 2-tier Organization collaboration session inspection payload."""

    session: Annotated[
        OrganizationCollabSessionSchema,
        Field(description="Collaboration session metadata."),
    ]
    team_runs: Annotated[
        list[OrganizationCollabTeamRunSchema],
        Field(alias="teamRuns", description="Ordered child Team DAG-run bindings."),
    ]
    packets: Annotated[
        list[OrganizationCollabPacketSchema],
        Field(description="Ordered official external collaboration packets."),
    ]
    delegated_receipts: Annotated[
        list[OrganizationCollabDelegatedReceiptSchema],
        Field(
            alias="delegatedReceipts",
            description="Ordered CEO full-delegation arbitration receipts.",
        ),
    ]


class DeleteOrganizationCollabResponse(StrictSchemaModel):
    """Authoritative hard-delete receipt for one 2-tier Organization collaboration session."""

    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Owning Organization UUID."),
    ]
    collab_session_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="collabSessionId", description="Target collaboration session UUID."),
    ]
    deleted: Annotated[
        bool,
        Field(description="True when the collaboration session existed and was hard-deleted."),
    ]
    deleted_dag_run_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(
            alias="deletedDagRunIds",
            description="Child Team DAG-run UUIDs hard-deleted alongside the session.",
        ),
    ]
