"""Response, seat snapshot, turn, step, and session schemas for Console Discussion Arena."""

from typing import Annotated, Literal

from pydantic import Field

from app.console.schema.discussion.console_discussion_epoch_schema import (
    DiscussionEpochCompletionSchema,
    DiscussionInterventionReceiptSchema,
    DiscussionPendingExtensionSchema,
    DiscussionPlanHistoryItemSchema,
)
from app.console.schema.discussion.console_discussion_multiparty_outcome_schema import (
    DiscussionAssistantReceiptSchema,
    DiscussionBudgetStateSchema,
    DiscussionEpochArchiveSchema,
    DiscussionFinalStanceSchema,
    DiscussionIssueSchema,
    DiscussionOutcomeAxesSchema,
    DiscussionParticipantFailureSchema,
    DiscussionPhasePlanSchema,
    DiscussionResolutionDraftSchema,
    DiscussionStepAttributionSchema,
    DiscussionTurnAttributionSchema,
)
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionInputBaselineSchema,
    DiscussionSpecSchema,
)
from app.console.schema.types.console_discussion_types import (
    WireDiscussionActionKind,
    WireDiscussionCompactionSource,
    WireDiscussionContextPreset,
    WireDiscussionPhaseKind,
    WireDiscussionRole,
    WireDiscussionRound1Mode,
    WireDiscussionSeatProvider,
    WireDiscussionStatus,
    WireDiscussionStepStatus,
    WireDiscussionTurnRole,
)
from app.orchestration.schema.types.dag_run_types import DagRunRoleKind
from app.shared.base_schema import StrictSchemaModel


class DiscussionSeatAssistantSpecSchema(StrictSchemaModel):
    """Configured backstage scouting assistant model for a Discussion debater seat."""

    id: Annotated[
        str,
        Field(description="Catalog assistant model identifier.", min_length=1, max_length=128),
    ]
    label: Annotated[str | None, Field(description="Optional assistant display label.")]
    provider: Annotated[
        WireDiscussionSeatProvider, Field(description="Target CLI provider for assistant runs.")
    ]
    model_id: Annotated[
        str,
        Field(
            alias="modelId",
            description="CLI model flag identifier for assistant runs.",
            min_length=1,
            max_length=128,
        ),
    ]
    effect: Annotated[
        str,
        Field(
            description="Reasoning effort level for assistant runs.",
            min_length=1,
            max_length=64,
        ),
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            description="Optional assistant-only attached skill identifiers.",
        ),
    ]


class DiscussionSeatSpecSchema(StrictSchemaModel):
    """Configured model, effect, and backstage assistant assignment for one Discussion seat."""

    id: Annotated[str, Field(description="Catalog model identifier.", min_length=1, max_length=128)]
    label: Annotated[str | None, Field(description="Optional display label.")]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Target CLI provider.")]
    model_id: Annotated[
        str,
        Field(
            alias="modelId",
            description="CLI model flag identifier.",
            min_length=1,
            max_length=128,
        ),
    ]
    effect: Annotated[
        str, Field(description="Reasoning effort level.", min_length=1, max_length=64)
    ]
    assistant_count: Annotated[
        int,
        Field(
            alias="assistantCount",
            description="Number of silent backstage assistants assigned to this seat (0..=3).",
            ge=0,
            le=3,
        ),
    ]
    assistant: Annotated[
        DiscussionSeatAssistantSpecSchema | None,
        Field(description="Configured backstage assistant model spec when assistantCount > 0."),
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            description="Optional seat-scoped attached skill identifiers.",
        ),
    ]


class DiscussionModelsSchema(StrictSchemaModel):
    """Model configuration for 3-seat Triad or 4-to-6-seat Roundtable Discussion sessions."""

    a: Annotated[DiscussionSeatSpecSchema, Field(description="Participant A seat.")]
    moderator: Annotated[DiscussionSeatSpecSchema, Field(description="Moderator seat.")]
    b: Annotated[DiscussionSeatSpecSchema, Field(description="Participant B seat.")]
    c: Annotated[
        DiscussionSeatSpecSchema | None,
        Field(description="Optional Participant C seat for 4-to-6-seat Roundtable sessions."),
    ]
    d: Annotated[
        DiscussionSeatSpecSchema | None,
        Field(description="Optional Participant D seat for 5-to-6-seat Roundtable sessions."),
    ]
    e: Annotated[
        DiscussionSeatSpecSchema | None,
        Field(description="Optional Participant E seat for 6-seat Roundtable sessions."),
    ]


class DiscussionAppliedPersonaSchema(StrictSchemaModel):
    """Resolved persona snapshot applied to one Discussion seat."""

    persona_id: Annotated[
        str, Field(alias="personaId", description="Applied persona identifier.", min_length=1)
    ]
    display_name: Annotated[
        str, Field(alias="displayName", description="Applied persona display name.", min_length=1)
    ]
    instructions: Annotated[str, Field(description="Resolved persona instructions text.")]


class DiscussionAppliedPersonasSchema(StrictSchemaModel):
    """Resolved 3-to-6-seat persona snapshot persisted on a Discussion session."""

    a: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Participant A seat."),
    ]
    moderator: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Moderator seat."),
    ]
    b: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Participant B seat."),
    ]
    c: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Participant C seat."),
    ]
    d: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Participant D seat."),
    ]
    e: Annotated[
        DiscussionAppliedPersonaSchema | None,
        Field(description="Applied persona for Participant E seat."),
    ]


class DiscussionAdrReceiptSchema(StrictSchemaModel):
    """Receipt confirming a human-approved ADR saved into Alexandria."""

    note_id: Annotated[
        str, Field(alias="noteId", description="Alexandria note identifier.", min_length=1)
    ]
    path: Annotated[str, Field(description="Vault-relative Markdown note path.", min_length=1)]
    content_hash: Annotated[
        str, Field(alias="contentHash", description="Stored note content hash.", min_length=1)
    ]
    wikilink: Annotated[str, Field(description="Alexandria wikilink reference.", min_length=1)]
    saved_at_ms: Annotated[
        int, Field(alias="savedAtMs", description="Commit epoch milliseconds.", ge=0)
    ]


class DiscussionStepSchema(StrictSchemaModel):
    """Stateful execution step inside one Discussion session plan."""

    step_index: Annotated[int, Field(alias="stepIndex", description="Zero-based index.", ge=0)]
    round: Annotated[int, Field(description="One-based round number.", ge=1)]
    role: Annotated[WireDiscussionRole, Field(description="Participant seat.")]
    opening: Annotated[bool, Field(description="True for opening turn.")]
    convergence_gate: Annotated[
        bool, Field(alias="convergenceGate", description="True when gate step.")
    ]
    blind_parallel: Annotated[
        bool,
        Field(
            alias="blindParallel",
            description="True when Round 1 steps execute concurrently without seeing each other.",
        ),
    ]
    is_steering: Annotated[
        bool, Field(alias="isSteering", description="True for human-steered turn.")
    ]
    short_label: Annotated[
        str, Field(alias="shortLabel", description="Compact orbital step label.", min_length=1)
    ]
    title: Annotated[str, Field(description="Readable step title.", min_length=1)]
    instruction: Annotated[str, Field(description="Step prompt instruction.", min_length=1)]
    status: Annotated[WireDiscussionStepStatus, Field(description="Step lifecycle status.")]


class DiscussionActiveStepSchema(StrictSchemaModel):
    """Currently executing step metadata on a running Discussion session."""

    step_index: Annotated[int, Field(alias="stepIndex", description="Active step index.", ge=0)]
    role: Annotated[WireDiscussionRole, Field(description="Speaking seat.")]
    model: Annotated[str, Field(description="Active model id.", min_length=1)]
    label: Annotated[str, Field(description="Short step label.", min_length=1)]
    title: Annotated[str, Field(description="Active step title.", min_length=1)]
    round: Annotated[int, Field(description="Current round number.", ge=1)]
    participant_id: Annotated[
        str | None, Field(alias="participantId", description="Active multi-party participant id.")
    ]
    phase_id: Annotated[
        str | None, Field(alias="phaseId", description="Active multi-party phase identifier.")
    ]


class DiscussionTurnCliEventSchema(StrictSchemaModel):
    """Compact Runner CLI event recorded on a persisted turn."""

    sequence: Annotated[int, Field(description="Monotonic event sequence.", ge=0)]
    event_type: Annotated[
        str, Field(alias="event_type", description="CLI event type.", min_length=1)
    ]
    item_type: Annotated[str | None, Field(alias="item_type", description="Optional item kind.")]
    status: Annotated[str | None, Field(description="Optional item status.")]


class DiscussionTurnSchema(StrictSchemaModel):
    """Persisted transcript turn from a participant or human intervention."""

    turn_seq: Annotated[int, Field(alias="turnSeq", description="1-based turn index.", ge=1)]
    role: Annotated[WireDiscussionTurnRole, Field(description="Author role.")]
    model: Annotated[str, Field(description="Model identifier or user.", min_length=1)]
    text: Annotated[str, Field(description="Turn markdown body.")]
    reasoning_summary: Annotated[
        str | None, Field(alias="reasoningSummary", description="Optional reasoning trace summary.")
    ]
    job_id: Annotated[str, Field(alias="jobId", description="Runner run id.", min_length=1)]
    round_index: Annotated[int, Field(alias="roundIndex", description="Round number.", ge=1)]
    step_label: Annotated[
        str | None, Field(alias="stepLabel", description="Compact step badge label.")
    ]
    is_steering: Annotated[bool, Field(alias="isSteering", description="True for steered turns.")]
    events: Annotated[
        list[DiscussionTurnCliEventSchema], Field(description="Compact CLI telemetry events.")
    ]
    latency_ms: Annotated[
        int | None,
        Field(alias="latencyMs", description="Wall-clock turn duration in milliseconds.", ge=0),
    ]
    created_at_ms: Annotated[
        int, Field(alias="createdAtMs", description="Creation epoch milliseconds.", ge=0)
    ]


class DiscussionLiveEventSchema(StrictSchemaModel):
    """Normalized live Runner activity frame emitted during active steps."""

    sequence: Annotated[int, Field(description="Event sequence number.", ge=1)]
    event_type: Annotated[str, Field(alias="eventType", description="Raw CLI event type.")]
    item_type: Annotated[str | None, Field(alias="itemType", description="Optional CLI item type.")]
    status: Annotated[str | None, Field(description="Optional CLI status.")]
    action_kind: Annotated[
        WireDiscussionActionKind, Field(alias="actionKind", description="UI activity category.")
    ]
    action_label: Annotated[str, Field(alias="actionLabel", description="Display activity label.")]
    detail: Annotated[str | None, Field(description="Optional activity detail.")]
    reasoning_summary: Annotated[
        str | None, Field(alias="reasoningSummary", description="Live reasoning text.")
    ]
    text_preview: Annotated[
        str | None, Field(alias="textPreview", description="Live partial text.")
    ]


class DiscussionCompactionItemSchema(StrictSchemaModel):
    """Per-round or moderator-triggered context compaction ledger snapshot."""

    compaction_id: Annotated[
        str, Field(alias="compactionId", description="Unique compaction entry id.", min_length=1)
    ]
    round_index: Annotated[
        int, Field(alias="roundIndex", description="1-based Discussion round covered.", ge=1)
    ]
    up_to_turn_seq: Annotated[
        int,
        Field(alias="upToTurnSeq", description="1-based inclusive turn sequence cutoff.", ge=1),
    ]
    source: Annotated[
        WireDiscussionCompactionSource,
        Field(description="Generator origin: auto or moderator."),
    ]
    headline: Annotated[str, Field(description="Concise compaction headline.")]
    summary_markdown: Annotated[
        str, Field(alias="summaryMarkdown", description="Structured Markdown compaction summary.")
    ]
    prompt_chars: Annotated[
        int,
        Field(alias="promptChars", description="Prompt character count after compaction.", ge=0),
    ]
    prompt_bytes: Annotated[
        int,
        Field(alias="promptBytes", description="Prompt UTF-8 byte count after compaction.", ge=0),
    ]
    budget_chars: Annotated[
        int, Field(alias="budgetChars", description="Configured prompt character budget.", ge=1)
    ]
    budget_bytes: Annotated[
        int, Field(alias="budgetBytes", description="Configured prompt UTF-8 byte budget.", ge=1)
    ]
    anchored_turn_seqs: Annotated[
        list[int], Field(alias="anchoredTurnSeqs", description="Preserved anchor turn sequences.")
    ]
    omitted_turn_seqs: Annotated[
        list[int], Field(alias="omittedTurnSeqs", description="Omitted non-anchor turn sequences.")
    ]
    created_at_ms: Annotated[
        int, Field(alias="createdAtMs", description="Compaction creation epoch ms.", ge=0)
    ]


class DiscussionMemberOpenerSchema(StrictSchemaModel):
    """A DAG run member that opened the discussion."""

    kind: Annotated[Literal["member"], Field(description="Member opener discriminator.")]
    dag_run_id: Annotated[
        str, Field(alias="dagRunId", description="DAG run of the member.", min_length=1)
    ]
    member_id: Annotated[str, Field(alias="memberId", description="Run member id.", min_length=1)]
    roster_name: Annotated[
        str, Field(alias="rosterName", description="Member name in the run roster.", min_length=1)
    ]
    role_kind: Annotated[
        DagRunRoleKind, Field(alias="roleKind", description="Role kind of the member in the run.")
    ]
    team_id: Annotated[
        str | None,
        Field(alias="teamId", description="Team of the run, or null when it has none."),
    ]
    organization_id: Annotated[
        str | None,
        Field(
            alias="organizationId",
            description="Organization of the Team, or null when it has none.",
        ),
    ]


class DiscussionOperatorOpenerSchema(StrictSchemaModel):
    """The operator opened the discussion."""

    kind: Annotated[Literal["operator"], Field(description="Operator opener discriminator.")]


class DiscussionOriginSchema(StrictSchemaModel):
    """Who opened the discussion, and for what."""

    purpose: Annotated[str, Field(description="Stated purpose of the discussion.", min_length=1)]
    opened_by: Annotated[
        DiscussionMemberOpenerSchema | DiscussionOperatorOpenerSchema,
        Field(alias="openedBy", discriminator="kind", description="Who opened the discussion."),
    ]


class DiscussionSessionResponse(StrictSchemaModel):
    """Complete Orchestration-owned Discussion session state projection."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Unique session identifier.", min_length=1)
    ]
    request_id: Annotated[
        str, Field(alias="requestId", description="Request correlation id.", min_length=1)
    ]
    title: Annotated[str, Field(description="Derived or renamed session title.", min_length=1)]
    goal: Annotated[str, Field(description="Original discussion goal.", min_length=1)]
    origin: Annotated[
        DiscussionOriginSchema | None,
        Field(description="Who opened the discussion and why, or null when not recorded."),
    ]
    preset_id: Annotated[
        str, Field(alias="presetId", description="Applied harness preset slug.", min_length=1)
    ]
    context_preset: Annotated[
        WireDiscussionContextPreset,
        Field(
            alias="contextPreset",
            description="Applied context window and skill budget preset ('standard' or 'deep').",
        ),
    ]
    harness_version: Annotated[
        str, Field(alias="harnessVersion", description="Applied harness version.", min_length=1)
    ]
    status: Annotated[WireDiscussionStatus, Field(description="Durable session lifecycle status.")]
    workspace_id: Annotated[
        str | None, Field(alias="workspaceId", description="Optional Workspace id.")
    ]
    workspace_name: Annotated[
        str | None, Field(alias="workspaceName", description="Optional Workspace display name.")
    ]
    workspace_path: Annotated[
        str | None, Field(alias="workspacePath", description="Optional read-only folder path.")
    ]
    models: Annotated[
        DiscussionModelsSchema,
        Field(description="3-seat Triad or 4-to-6-seat Roundtable model specification."),
    ]
    round1_mode: Annotated[
        WireDiscussionRound1Mode | None,
        Field(
            alias="round1Mode",
            description=(
                "Applied Round 1 execution mode ('parallel' or 'sequential') "
                "for 4-to-6-seat Roundtable sessions, or null for 3-seat Triad."
            ),
        ),
    ]
    personas: Annotated[
        DiscussionAppliedPersonasSchema,
        Field(description="Applied role persona instructions snapshot."),
    ]
    attached_skills: Annotated[
        list[str], Field(alias="attachedSkills", description="Attached skill identifiers.")
    ]
    image_paths: Annotated[
        list[str],
        Field(
            alias="imagePaths",
            description="Staged local raster image paths attached to this Discussion session.",
        ),
    ]
    enable_web_search: Annotated[
        bool, Field(alias="enableWebSearch", description="Web search toggle.")
    ]
    enable_ui_mockups: Annotated[
        bool,
        Field(
            alias="enableUiMockups",
            description="Enable inline UI mockup generation in discussion turns and final synthesis.",
        ),
    ]
    round_counter: Annotated[
        int, Field(alias="roundCounter", description="Current highest round.", ge=1)
    ]
    max_rounds: Annotated[
        int, Field(alias="maxRounds", description="Maximum configured rounds.", ge=2)
    ]
    steps: Annotated[list[DiscussionStepSchema], Field(description="Ordered execution steps.")]
    active_step: Annotated[
        DiscussionActiveStepSchema | None,
        Field(alias="activeStep", description="Currently executing step or null."),
    ]
    active_steps: Annotated[
        list[DiscussionActiveStepSchema],
        Field(alias="activeSteps", description="All concurrently executing steps."),
    ]
    turns: Annotated[list[DiscussionTurnSchema], Field(description="Persisted discussion turns.")]
    compactions: Annotated[
        list[DiscussionCompactionItemSchema],
        Field(description="Per-round and moderator-triggered prompt compaction snapshots."),
    ]
    live_events: Annotated[
        list[DiscussionLiveEventSchema],
        Field(alias="liveEvents", description="Live CLI activity buffered for active step."),
    ]
    unavailable_message: Annotated[
        str | None, Field(alias="unavailableMessage", description="Optional diagnostic failure.")
    ]
    quota_exhausted_role: Annotated[
        WireDiscussionRole | None,
        Field(
            alias="quotaExhaustedRole",
            description="Participant seat whose quota exhaustion paused the session.",
        ),
    ]
    participant_failures: Annotated[
        list[DiscussionParticipantFailureSchema],
        Field(
            alias="participantFailures",
            description="Per-seat failures preserved across concurrent parallel execution.",
        ),
    ]
    spec_revision: Annotated[
        int,
        Field(alias="specRevision", description="Monotonic frozen DiscussionSpec revision.", ge=0),
    ]
    spec: Annotated[
        DiscussionSpecSchema | None,
        Field(description="Frozen multi-party DiscussionSpec snapshot."),
    ]
    current_phase: Annotated[
        WireDiscussionPhaseKind | None,
        Field(alias="currentPhase", description="Current v0.2 deliberation phase."),
    ]
    current_baseline: Annotated[
        DiscussionInputBaselineSchema | None,
        Field(alias="currentBaseline", description="Current phase input baseline."),
    ]
    budget: Annotated[
        DiscussionBudgetStateSchema | None,
        Field(description="Two-pool call budget tracker protecting draft & closing reserves."),
    ]
    issues: Annotated[
        list[DiscussionIssueSchema],
        Field(description="Structured deliberation issues tracked across Phases 2..5."),
    ]
    phase_plans: Annotated[
        list[DiscussionPhasePlanSchema],
        Field(alias="phasePlans", description="Validated Phase 3 cross-review plans."),
    ]
    resolution_drafts: Annotated[
        list[DiscussionResolutionDraftSchema],
        Field(alias="resolutionDrafts", description="Phase 3.5 provisional resolution drafts."),
    ]
    final_stances: Annotated[
        list[DiscussionFinalStanceSchema],
        Field(alias="finalStances", description="Phase 4 explicit participant final stances."),
    ]
    outcome_axes: Annotated[
        DiscussionOutcomeAxesSchema | None,
        Field(alias="outcomeAxes", description="Four-axis authoritative deliberation outcome."),
    ]
    pause_reason: Annotated[
        str | None,
        Field(alias="pauseReason", description="Explicit pause reason when halted fail-closed."),
    ]
    turn_attributions: Annotated[
        list[DiscussionTurnAttributionSchema],
        Field(alias="turnAttributions", description="Multi-party turn attribution records."),
    ]
    step_attributions: Annotated[
        list[DiscussionStepAttributionSchema],
        Field(alias="stepAttributions", description="Multi-party step attribution records."),
    ]
    epoch_archives: Annotated[
        list[DiscussionEpochArchiveSchema],
        Field(
            alias="epochArchives",
            description="Finished continuation epochs, oldest first (empty when none).",
        ),
    ]
    assistant_receipts: Annotated[
        list[DiscussionAssistantReceiptSchema],
        Field(
            alias="assistantReceipts",
            description="Redacted per-seat backstage assistant lifecycle receipts.",
        ),
    ]
    stopped_by_user: Annotated[
        bool, Field(alias="stoppedByUser", description="True if stopped explicitly.")
    ]
    pending_interventions_count: Annotated[
        int,
        Field(
            alias="pendingInterventionsCount",
            description="Queued steering interventions.",
            ge=0,
        ),
    ]
    favorite: Annotated[bool, Field(description="Pinned favorite flag.")]
    parent_session_id: Annotated[
        str | None,
        Field(alias="parentSessionId", description="Parent session identifier when forked."),
    ]
    forked_from_turn_seq: Annotated[
        int | None,
        Field(
            alias="forkedFromTurnSeq",
            description="1-based inclusive parent turn sequence where branch forked.",
            ge=1,
        ),
    ]
    branch_label: Annotated[
        str | None,
        Field(alias="branchLabel", description="Display branch label for forked discussion."),
    ]
    adr_receipt: Annotated[
        DiscussionAdrReceiptSchema | None,
        Field(alias="adrReceipt", description="Committed Alexandria ADR receipt when saved."),
    ]
    epoch_completions: Annotated[
        list[DiscussionEpochCompletionSchema],
        Field(
            alias="epochCompletions",
            description="Ordered durable epoch completion records.",
        ),
    ]
    latest_completion: Annotated[
        DiscussionEpochCompletionSchema | None,
        Field(
            alias="latestCompletion",
            description="Most recent finalized epoch completion record.",
        ),
    ]
    pending_extension: Annotated[
        DiscussionPendingExtensionSchema | None,
        Field(
            alias="pendingExtension",
            description="Pending round extension approval prompt when paused at cap.",
        ),
    ]
    last_intervention_receipt: Annotated[
        DiscussionInterventionReceiptSchema | None,
        Field(
            alias="lastInterventionReceipt",
            description="Most recent commit-order human intervention receipt.",
        ),
    ]
    plan_history: Annotated[
        list[DiscussionPlanHistoryItemSchema],
        Field(
            alias="planHistory",
            description="Newest-first saved Moderator implementation plan history.",
        ),
    ]
    revision: Annotated[int, Field(description="Monotonic session state revision.", ge=1)]
    started_at_ms: Annotated[
        int, Field(alias="startedAtMs", description="Start epoch milliseconds.", ge=0)
    ]
    step_started_at_ms: Annotated[
        int | None, Field(alias="stepStartedAtMs", description="Active step start epoch ms.")
    ]
    created_at_ms: Annotated[
        int, Field(alias="createdAtMs", description="Created epoch milliseconds.", ge=0)
    ]
    updated_at_ms: Annotated[
        int, Field(alias="updatedAtMs", description="Last updated epoch milliseconds.", ge=0)
    ]


class DiscussionSessionSummarySchema(StrictSchemaModel):
    """Compact summary entry returned when listing Discussion sessions."""

    session_id: Annotated[str, Field(alias="sessionId", description="Session id.", min_length=1)]
    title: Annotated[str, Field(description="Display title.", min_length=1)]
    goal: Annotated[str, Field(description="Discussion prompt.", min_length=1)]
    origin: Annotated[
        DiscussionOriginSchema | None,
        Field(description="Who opened the discussion and why, or null when not recorded."),
    ]
    preset_id: Annotated[str, Field(alias="presetId", description="Preset slug.", min_length=1)]
    context_preset: Annotated[
        WireDiscussionContextPreset,
        Field(
            alias="contextPreset",
            description="Applied context window and skill budget preset ('standard' or 'deep').",
        ),
    ]
    status: Annotated[WireDiscussionStatus, Field(description="Session lifecycle status.")]
    workspace_id: Annotated[
        str | None, Field(alias="workspaceId", description="Optional Workspace id.")
    ]
    workspace_name: Annotated[
        str | None, Field(alias="workspaceName", description="Optional Workspace name.")
    ]
    workspace_path: Annotated[
        str | None, Field(alias="workspacePath", description="Optional Workspace path.")
    ]
    models: Annotated[DiscussionModelsSchema, Field(description="Seat models.")]
    attached_skills: Annotated[
        list[str], Field(alias="attachedSkills", description="Attached skill ids.")
    ]
    round_counter: Annotated[int, Field(alias="roundCounter", description="Current round.", ge=1)]
    max_rounds: Annotated[int, Field(alias="maxRounds", description="Max rounds.", ge=2)]
    turn_count: Annotated[int, Field(alias="turnCount", description="Turn count.", ge=0)]
    unavailable_message: Annotated[
        str | None, Field(alias="unavailableMessage", description="Optional diagnostic.")
    ]
    stopped_by_user: Annotated[
        bool, Field(alias="stoppedByUser", description="Explicit stop flag.")
    ]
    favorite: Annotated[bool, Field(description="Favorite pin flag.")]
    parent_session_id: Annotated[
        str | None,
        Field(alias="parentSessionId", description="Parent session identifier when forked."),
    ]
    forked_from_turn_seq: Annotated[
        int | None,
        Field(
            alias="forkedFromTurnSeq",
            description="1-based inclusive parent turn sequence where branch forked.",
            ge=1,
        ),
    ]
    branch_label: Annotated[
        str | None,
        Field(alias="branchLabel", description="Display branch label for forked discussion."),
    ]
    latest_completion: Annotated[
        DiscussionEpochCompletionSchema | None,
        Field(
            alias="latestCompletion",
            description="Most recent finalized epoch completion summary.",
        ),
    ]
    pending_extension: Annotated[
        DiscussionPendingExtensionSchema | None,
        Field(
            alias="pendingExtension",
            description="Pending round extension approval prompt when awaiting decision.",
        ),
    ]
    plan_count: Annotated[
        int,
        Field(
            alias="planCount",
            description="Total persisted implementation plan entries on the session.",
            ge=0,
        ),
    ]
    spec_revision: Annotated[
        int, Field(alias="specRevision", description="Monotonic frozen spec revision.", ge=0)
    ]
    participant_count: Annotated[
        int,
        Field(alias="participantCount", description="Total formal participants in roster.", ge=0),
    ]
    current_phase: Annotated[
        WireDiscussionPhaseKind | None,
        Field(alias="currentPhase", description="Current v0.2 deliberation phase."),
    ]
    pause_reason: Annotated[
        str | None, Field(alias="pauseReason", description="Explicit pause reason when halted.")
    ]
    protocol_id: Annotated[
        str | None, Field(alias="protocolId", description="Active moderator protocol identifier.")
    ]
    revision: Annotated[int, Field(description="Monotonic revision.", ge=1)]
    started_at_ms: Annotated[int, Field(alias="startedAtMs", description="Started epoch ms.", ge=0)]
    step_started_at_ms: Annotated[
        int | None, Field(alias="stepStartedAtMs", description="Active step start ms.")
    ]
    created_at_ms: Annotated[int, Field(alias="createdAtMs", description="Created epoch ms.", ge=0)]
    updated_at_ms: Annotated[int, Field(alias="updatedAtMs", description="Updated epoch ms.", ge=0)]


class DiscussionStatusResponse(StrictSchemaModel):
    """Status-only projection returned by Orchestration GET /v1/discussions/{session_id}/status."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Unique session identifier.", min_length=1)
    ]
    revision: Annotated[int, Field(description="Monotonic session state revision.", ge=1)]
    status: Annotated[WireDiscussionStatus, Field(description="Durable session lifecycle status.")]


class DiscussionListResponse(StrictSchemaModel):
    """Response returned by GET /diagnostics/console/discussions."""

    sessions: Annotated[
        list[DiscussionSessionSummarySchema], Field(description="Ordered Discussion summaries.")
    ]


class DiscussionDeleteResponse(StrictSchemaModel):
    """Response returned by DELETE /diagnostics/console/discussions/{session_id}."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Deleted session id.", min_length=1)
    ]
    deleted: Annotated[bool, Field(description="True when row was deleted.")]
