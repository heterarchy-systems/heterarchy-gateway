"""Strict schemas for Discussion epoch completions, extension prompts, receipts, and plan history."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_discussion_types import (
    WireDiscussionConsensusOutcome,
    WireDiscussionInterventionDisposition,
    WireDiscussionInterventionKind,
    WireDiscussionInterventionLifecycle,
    WireDiscussionRecommendedMode,
    WireDiscussionTerminationReason,
)
from app.shared.base_schema import StrictSchemaModel


class DiscussionEpochCompletionSchema(StrictSchemaModel):
    """Durable completion record finalized atomically for one Discussion epoch."""

    epoch_number: Annotated[
        int, Field(alias="epochNumber", description="1-based epoch ordinal.", ge=1)
    ]
    conclusion_turn_seq: Annotated[
        int,
        Field(
            alias="conclusionTurnSeq",
            description="Authoritative turn sequence of the Moderator final synthesis turn.",
            ge=0,
        ),
    ]
    ended_at_ms: Annotated[
        int, Field(alias="endedAtMs", description="Epoch completion epoch milliseconds.", ge=0)
    ]
    termination_reason: Annotated[
        WireDiscussionTerminationReason,
        Field(alias="terminationReason", description="Authoritative reason the epoch ended."),
    ]
    consensus_outcome: Annotated[
        WireDiscussionConsensusOutcome,
        Field(alias="consensusOutcome", description="Classified consensus outcome."),
    ]
    has_concrete_disagreement: Annotated[
        bool,
        Field(
            alias="hasConcreteDisagreement",
            description="True when synthesis retains concrete remaining disagreements.",
        ),
    ]
    summary_headline: Annotated[
        str,
        Field(
            alias="summaryHeadline",
            description="Concise 1-line summary headline describing the epoch completion.",
            min_length=1,
        ),
    ]


class DiscussionInterventionReceiptSchema(StrictSchemaModel):
    """Durable commit-order receipt returned when submitting a human intervention."""

    request_id: Annotated[
        str,
        Field(alias="requestId", description="Idempotent intervention request id.", min_length=1),
    ]
    assigned_epoch: Annotated[
        int, Field(alias="assignedEpoch", description="1-based epoch owning the condition.", ge=1)
    ]
    disposition: Annotated[
        WireDiscussionInterventionDisposition,
        Field(description="Whether intervention landed in current_epoch or next_epoch."),
    ]
    committed_at_ms: Annotated[
        int, Field(alias="committedAtMs", description="Receipt commit timestamp in ms.", ge=0)
    ]
    summary_headline: Annotated[
        str,
        Field(
            alias="summaryHeadline",
            description="User-facing confirmation summarizing assigned epoch disposition.",
            min_length=1,
        ),
    ]
    kind: Annotated[
        WireDiscussionInterventionKind | None,
        Field(
            description="Optional intervention classification (general or premise_override).",
        ),
    ]
    lifecycle: Annotated[
        WireDiscussionInterventionLifecycle | None,
        Field(
            description="Optional three-stage intervention lifecycle (accepted, applied, reviewed).",
        ),
    ]
    expected_boundary: Annotated[
        str | None,
        Field(
            alias="expectedBoundary",
            description="Optional phase or step boundary where the intervention takes effect.",
        ),
    ]


class DiscussionPendingExtensionSchema(StrictSchemaModel):
    """Interactive round extension prompt surfaced when maxRounds is reached unresolved."""

    epoch_number: Annotated[
        int, Field(alias="epochNumber", description="Epoch awaiting extension decision.", ge=1)
    ]
    suggested_extra_rounds: Annotated[
        int,
        Field(
            alias="suggestedExtraRounds",
            description="Default extra rounds proposed by Orchestration.",
            ge=1,
            le=3,
        ),
    ]
    reason: Annotated[
        str,
        Field(description="Explanation of unresolved disagreement or condition.", min_length=1),
    ]
    trigger_kind: Annotated[
        str,
        Field(
            alias="triggerKind", description="Condition kind triggering extension.", min_length=1
        ),
    ]
    requested_at_ms: Annotated[
        int, Field(alias="requestedAtMs", description="Prompt creation timestamp in ms.", ge=0)
    ]


class DiscussionExtensionDecisionRequest(ConsoleInputModel):
    """Approve or decline extending Discussion maxRounds after hitting an unresolved cap."""

    approve: Annotated[
        bool, Field(description="True to append extra rounds; false to finalize epoch now.")
    ]
    extra_rounds: Annotated[
        int | None,
        Field(
            alias="extraRounds",
            description="Optional extra round count when approved (clamped to 1..3).",
            ge=1,
            le=3,
        ),
    ] = None


class DiscussionPlanLaunchSchema(StrictSchemaModel):
    """Recorded DAG or Swarm execution launch linked to a saved implementation plan."""

    run_id: Annotated[
        str,
        Field(alias="runId", description="Launched Orchestration run identifier.", min_length=1),
    ]
    execution_mode: Annotated[
        str,
        Field(
            alias="executionMode", description="Execution engine mode (dag/swarm).", min_length=1
        ),
    ]
    title: Annotated[str, Field(description="Human-readable launch run title.", min_length=1)]
    launched_at_ms: Annotated[
        int, Field(alias="launchedAtMs", description="Launch epoch milliseconds.", ge=0)
    ]


class DiscussionPlanHistoryItemSchema(StrictSchemaModel):
    """Persisted Moderator implementation plan entry attached to a Discussion session."""

    plan_id: Annotated[
        str, Field(alias="planId", description="Unique persisted plan identifier.", min_length=1)
    ]
    plan_title: Annotated[
        str, Field(alias="planTitle", description="Generated plan title.", min_length=1)
    ]
    plan_prompt: Annotated[
        str,
        Field(alias="planPrompt", description="Structured implementation prompt.", min_length=1),
    ]
    recommended_mode: Annotated[
        WireDiscussionRecommendedMode,
        Field(alias="recommendedMode", description="Recommended execution mode (dag or swarm)."),
    ]
    moderator_model: Annotated[
        str,
        Field(
            alias="moderatorModel",
            description="Moderator model identifier that authored the plan.",
            min_length=1,
        ),
    ]
    cited_paths: Annotated[
        list[str],
        Field(alias="citedPaths", description="Workspace paths cited by the plan."),
    ]
    generated_at_ms: Annotated[
        int, Field(alias="generatedAtMs", description="Plan generation epoch milliseconds.", ge=0)
    ]
    launches: Annotated[
        list[DiscussionPlanLaunchSchema],
        Field(description="Recorded DAG or Swarm launches triggered from this plan."),
    ]


class RecordDiscussionPlanLaunchSchema(ConsoleInputModel):
    """Optional launch metadata attached via PATCH /diagnostics/console/discussions/{session_id}."""

    plan_id: Annotated[
        str | None,
        Field(
            alias="planId",
            description="Target planId (defaults to newest saved plan when omitted).",
            min_length=1,
            max_length=128,
        ),
    ] = None
    run_id: Annotated[
        str,
        Field(
            alias="runId",
            description="Launched Orchestration run identifier.",
            min_length=1,
            max_length=128,
        ),
    ]
    execution_mode: Annotated[
        str,
        Field(
            alias="executionMode",
            description="Execution mode used when launching the plan.",
            min_length=1,
            max_length=64,
        ),
    ]
    title: Annotated[str, Field(description="Launch run title.", min_length=1, max_length=240)]
    launched_at_ms: Annotated[
        int | None,
        Field(alias="launchedAtMs", description="Optional launch timestamp in ms.", ge=0),
    ] = None
